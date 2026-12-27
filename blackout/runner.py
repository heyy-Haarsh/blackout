"""Runs one attempt. A small state machine around the policy, with hard stops."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from .browser import Browser
from .models import Profile, RunResult, RunStatus, StepRecord, Task
from .policy import Policy, PolicyError


class Cancelled(Exception):
    """The person pressed Stop."""


def run_once(pw_browser, task: Task, profile: Profile, policy: Policy,
             repairs: list[str] | None = None, shots: Path | None = None, on_step=None) -> RunResult:
    b, res = None, RunResult(status=RunStatus.TOOL_ERROR, detail="not started")
    try:
        b = Browser(pw_browser, task.url, repairs, external=task.external)
        obs = res.start = b.observe()
        note = on_step or (lambda *a: None)

        def shoot(n):   # evidence only: never returned to the policy
            if not shots:
                return None
            shots.mkdir(parents=True, exist_ok=True)
            b.page.screenshot(path=str(shots / f"{n:02d}.jpg"), type="jpeg", quality=62)
            return f"{shots.name}/{n:02d}.jpg"
        note(0, None, obs, shoot(0), None)
        history: list[tuple[str, str]] = []
        visits: Counter = Counter()
        for n in range(1, task.max_steps + 1):
            action = policy.decide(obs, history)
            if action.kind == "give_up":
                res.status, res.detail = RunStatus.STUCK, f"the agent gave up: {action.reason}" if action.reason else "the agent gave up"
                return res
            if action.kind == "done":
                ok = bool(b.page.evaluate(task.success_js))
                # A "find out" task needs the answer, not just a page that contains it.
                ok = ok and all(s.value.casefold() in action.text.casefold() for s in task.steps if s.do == "hear")
                res.status = RunStatus.COMPLETED if ok else RunStatus.STUCK
                res.detail = "goal check passed" if ok else "the agent said done, but the goal check failed"
                return res
            b.act(action)
            after = b.observe()
            b.guard()
            shot = shoot(n)
            note(n, action, after, shot, b.rect() if shots else None)
            res.records.append(StepRecord(n=n, action=action, before=obs, after=after, url=b.page.url,
                                          at=datetime.now(timezone.utc).isoformat(timespec="seconds"), screenshot=shot))
            history.append((action.kind, after.speech()))
            if action.kind in ("tab", "shift_tab", "next_item"):
                visits[b.focus_id()] += 1
                if visits.most_common(1)[0][1] >= 3:
                    res.status, res.detail = RunStatus.STUCK, "went round the same controls without progress"
                    return res
            else:
                visits.clear()
                if len(history) >= 4 and len(set(history[-4:])) == 1:
                    res.status, res.detail = RunStatus.STUCK, "repeated the same step without progress"
                    return res
            obs = after
        res.status, res.detail = RunStatus.STUCK, "step limit reached"
    except PolicyError as e:
        res.status, res.detail = RunStatus.TOOL_ERROR, f"model error: {e}"
    except Cancelled:
        raise
    except Exception as e:  # browser crash, timeout, navigation failure
        res.status, res.detail = RunStatus.TOOL_ERROR, f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        if b:
            b.close()
    return res
