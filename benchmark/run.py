"""python -m benchmark.run  -> runs every pair in both profiles and compares with ground truth."""
from __future__ import annotations
import json
import os
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright
from blackout.browser import launch
from blackout.models import Observation, Profile
from blackout.policy import LLMPolicy, PolicyError, RulePolicy
from blackout.verdict import evaluate
from .scenarios import DEMO, PAGES, S


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a): pass


def serve():
    for s in S + DEMO:
        s.write()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(PAGES)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


QUICK = ("name_bad", "name_good", "live_bad", "trap_bad", "neg_agent_confused")


def preflight(task):
    """One small request, so a wrong key or model name is found before the long run."""
    missing = [k for k in ("BLACKOUT_LLM_URL", "BLACKOUT_LLM_MODEL") if not os.environ.get(k)]
    if missing:
        sys.exit("Set these first: " + ", ".join(missing))
    try:
        a = LLMPolicy(task, Profile.KEYBOARD).decide(Observation(role="link", name="Help"), [])
        print(f"Model connection works. First answer: {a.kind}")
    except PolicyError as e:
        sys.exit(f"The model did not answer correctly. Check the key, model name and address.\n{e}")


def matches(s, got, ai: bool) -> bool:
    """`neg_agent_confused` works but has unexpected wording, so an agent that understands it may rightly finish."""
    return True if ai and s.id == "neg_agent_confused" and got[0] == "completed" else False


def main(out=Path("out"), policy="rule", quick=False):
    make = {"rule": RulePolicy, "llm": LLMPolicy}[policy]
    srv, base = serve()
    if policy == "llm":
        preflight(S[0].task(base))
    cases = [(s, p) for s in S for p in Profile if not quick or (s.id in QUICK and p == Profile.KEYBOARD)]
    made = []

    def make_policy(task, profile):
        made.append(make(task, profile))
        return made[-1]
    make_policy.__name__ = make.__name__
    rows, t0 = [], time.time()
    with sync_playwright() as p:
        br = launch(p)
        for s, prof in cases:
            want = getattr(s, prof.value)
            d = out / f"{s.id}-{prof.value}"
            c = evaluate(br, s.task(base), prof, make_policy, shots=d)
            d.mkdir(parents=True, exist_ok=True)
            (d / "evidence.json").write_text(c.model_dump_json(indent=2), encoding="utf-8")
            got = (c.verdict.value, c.cause.kind if c.cause else None)
            match = got == want or matches(s, got, policy == "llm")
            rows.append({"scenario": s.id, "profile": prof.value, "expected": want, "got": got, "match": match,
                         "axe": c.axe_rules, "why": c.why,
                         "runs": [[r.status.value, r.detail, len(r.records)] for r in c.runs + c.repaired_runs]})
            print(f"{'ok  ' if match else 'MISS'} {s.id:22}{prof.value:10}{got[0]:19}{got[1] or ''}", flush=True)
        br.close()
    srv.shutdown()
    barrier = lambda r, k: r[k][0] == "confirmed_barrier"
    tp = sum(barrier(r, "got") and r["match"] for r in rows)
    fp = sum(barrier(r, "got") and not r["match"] for r in rows)
    fn = sum(barrier(r, "expected") and not r["match"] for r in rows)
    summary = {"policy": policy, "cases": len(rows), "matches": sum(r["match"] for r in rows), "true_barriers_found": tp,
               "false_barriers": fp, "missed_barriers": fn, "seconds": round(time.time() - t0, 1),
               "model": os.environ.get("BLACKOUT_LLM_MODEL", "") if policy == "llm" else "", "quick": quick,
               "tokens": sum(getattr(m, "tokens", 0) for m in made)}
    out.mkdir(exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    r = main(policy="llm" if "llm" in sys.argv else "rule", quick="quick" in sys.argv)
    sys.exit(0 if r["matches"] == r["cases"] else 1)
