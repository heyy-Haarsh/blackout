"""The decision rule. Default is INCONCLUSIVE; a barrier must be earned."""
from __future__ import annotations
from pathlib import Path
from typing import Callable
from . import checks
from .models import CaseResult, Profile, RunResult, RunStatus, Task, Verdict
from .policy import Policy, RulePolicy
from .runner import run_once

MakePolicy = Callable[[Task, Profile], Policy]


def finished(runs: list[RunResult]) -> bool:
    return all(r.status == RunStatus.COMPLETED for r in runs)


def evaluate(pw_browser, task: Task, profile: Profile, make_policy: MakePolicy = RulePolicy,
             repeats: int = 3, shots: Path | None = None, emit: Callable[[dict], None] | None = None) -> CaseResult:
    say = emit or (lambda e: None)
    say({"type": "phase", "phase": "mouse"})
    ok, why = checks.control_run(pw_browser, task)
    say({"type": "mouse", "ok": ok, "detail": why})
    case = CaseResult(task=task, profile=profile, verdict=Verdict.INVALID_TASK, why=why, control_ok=ok,
                      environment={"browser": f"Chromium {pw_browser.version}", "viewport": "1000x700",
                                   "agent": getattr(make_policy, "__name__", "custom"), "repeats": str(repeats)})
    if not ok:
        return case

    def attempt(row: str, fixes: tuple[int, ...] = ()):
        repairs, out = [checks.repair_js(task, case.findings[k]) for k in fixes], []
        for i in range(repeats):
            say({"type": "attempt", "row": row, "n": i + 1, "of": repeats, "fixes": list(fixes)})

            def note(n, action, obs, shot, rect):
                say({"type": "step", "row": row, "attempt": i + 1, "n": n, "action": action.kind if action else "start",
                     "text": action.text if action else "", "reason": action.reason if action else "",
                     "speech": obs.speech(), "shot": shot, "rect": rect})
            r = run_once(pw_browser, task, profile, make_policy(task, profile), repairs,
                         shots / row if shots and i == 0 else None, note)
            say({"type": "attempt_end", "row": row, "n": i + 1, "status": r.status.value, "detail": r.detail})
            out.append(r)
        return out

    say({"type": "phase", "phase": "attempts"})
    case.runs = attempt("original")
    say({"type": "phase", "phase": "checks"})
    try:
        case.axe_rules = checks.axe_rules(pw_browser, task)
        case.findings = checks.inspect(pw_browser, task)
    except Exception as e:
        case.verdict, case.why = Verdict.INCONCLUSIVE, f"The code checks could not finish ({type(e).__name__})."
        return case
    say({"type": "findings", "findings": [f.model_dump() for f in case.findings], "axe": case.axe_rules})

    status = {r.status for r in case.runs}
    if status == {RunStatus.COMPLETED}:
        case.verdict, case.why = Verdict.COMPLETED, f"The agent finished the task in all {repeats} attempts."
        return case
    case.verdict = Verdict.INCONCLUSIVE
    if RunStatus.TOOL_ERROR in status:
        bad = next(r for r in case.runs if r.status == RunStatus.TOOL_ERROR)
        case.why = f"The browser or AI model failed, so this says nothing about the website. Details: {bad.detail}"
        return case
    if len(status) > 1:
        case.why = "The attempts gave different results, so the cause is not clear."
        return case
    if not case.findings:
        case.why = "The agent got stuck, but the code checks found no barrier on the task's path."
        return case

    for k, f in enumerate(case.findings):   # one repair at a time, so the cause is isolated
        say({"type": "phase", "phase": "repair", "finding": k})
        runs = attempt(f"repair{k}", (k,))
        if finished(runs):
            case.verdict, case.cause, case.causes, case.repaired_runs = Verdict.CONFIRMED_BARRIER, f, [f], runs
            case.why = (f"It failed {repeats} of {repeats} attempts. With only this problem repaired, "
                        f"it finished {repeats} of {repeats}.")
            return case
    case.why = "The code checks found possible problems, but repairing them did not let the agent finish."
    if len(case.findings) < 2:
        return case

    # No single repair was enough. Try them all together, then drop each one that turns out not to matter.
    need, tries = tuple(range(len(case.findings))), 0
    runs = attempt("set0", need)
    if not finished(runs):
        return case
    for k in need:
        if len(need) == 2:   # each one already failed alone, so both are needed
            break
        rest, tries = tuple(j for j in need if j != k), tries + 1
        if finished(less := attempt(f"set{tries}", rest)):
            need, runs = rest, less
    case.causes, case.repaired_runs = [case.findings[k] for k in need], runs
    case.verdict, case.cause = Verdict.CONFIRMED_BARRIER, case.causes[0]
    case.why = (f"It failed {repeats} of {repeats} attempts, and no single repair was enough. With these {len(need)} problems "
                f"repaired together, it finished {repeats} of {repeats}.")
    return case
