"""Builds one self-contained page that replays saved tests with no server or internet.

python -m blackout.export            records the demo tests again and writes demo/blackout-demo.html
"""
from __future__ import annotations
import base64
import json
import re
from pathlib import Path

WEB, ROOT = Path(__file__).parent / "web", Path(__file__).parent.parent
DATA = ROOT / "data"


def page(run_ids: list[str], benchmark: dict | None = None, data: Path | None = None) -> str:
    from benchmark.scenarios import ALL
    from .server import task_info
    data = data or DATA
    runs, shots, seen, tasks = [], {}, {}, {}
    for rid in run_ids:
        r = json.loads((data / rid / "run.json").read_text(encoding="utf-8"))
        for e in r["events"]:
            if e.get("shot"):
                raw = (data / rid / "shots" / e["shot"]).read_bytes()
                if raw not in seen:   # identical pictures are stored once
                    seen[raw] = f"s{len(seen)}"
                    shots[seen[raw]] = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
                e["shot"] = seen[raw]
        tid = r["case"]["task"]["id"]
        tasks[tid] = task_info(ALL[tid]) if tid in ALL else {"id": tid, "group": "custom", "base": tid, "fixed": False, "name": "Your page",
                                                              "about": r["case"]["task"]["url"], "goal": r["case"]["task"]["goal"]}
        runs.append({"id": rid, "task": tid, "profile": r["case"]["profile"], "agent": r["agent"], "record": {k: v for k, v in r.items() if k != "events"},
                     "events": r["events"]})
    payload = json.dumps({"tasks": list(tasks.values()), "runs": runs, "shots": shots, "benchmark": benchmark or {}}, ensure_ascii=False)
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "app.css").read_text(encoding="utf-8")
    css = re.sub(r"url\(fonts/([^)]+)\)", lambda m: "url(data:font/woff2;base64," + base64.b64encode((WEB / "fonts" / m[1]).read_bytes()).decode() + ")", css)
    js = (WEB / "app.js").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="app.css">', f"<style>{css}</style>")
    # "<" is escaped, so page text in the evidence can never break out of the script tag
    return html.replace('<script src="app.js" defer></script>', "<script>window.BLACKOUT=" + payload.replace("<", "\\u003c") + "</script>") \
        .replace("</body>", f"<script>{js}</script></body>")


def record(out: Path = ROOT / "demo" / "blackout-demo.html") -> Path:
    from fastapi.testclient import TestClient
    from benchmark.scenarios import DEMO, S
    from .server import app
    ids = []
    with TestClient(app) as c:
        def wait(jid):
            last = None
            with c.stream("GET", f"/api/jobs/{jid}/events") as r:
                for line in r.iter_lines():
                    if line.startswith("data: {\""):
                        last = json.loads(line[6:])
            return last
        for s in DEMO + S:
            for prof in ("keyboard", "reader"):
                jid = c.post("/api/runs", json={"task": s.id, "profile": prof}).json()["id"]
                print(f"{s.id:24}{prof:10}{wait(jid).get('verdict')}", flush=True)
                ids.append(jid)
        wait(c.post("/api/benchmark", json={}).json()["id"])
        bench = c.get("/api/benchmark").json()
    out.parent.mkdir(exist_ok=True)
    out.write_text(page(ids, bench), encoding="utf-8")
    print(f"Saved {out} ({out.stat().st_size // 1024} KB)")
    return out


if __name__ == "__main__":
    record()
