"""Local web app. Listens on this computer only. Start with: python -m blackout.server"""
from __future__ import annotations
import asyncio
import contextlib
import json
import re
import socket
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Literal
import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright
from pydantic import BaseModel, Field, SecretStr
from benchmark.run import matches, serve
from benchmark.scenarios import ALL, DEMO, S
from .browser import launch
from .models import Observation, Profile, Step, Task
from .policy import LLMPolicy, ModelConfig, PolicyError, RulePolicy
from .runner import Cancelled
from .verdict import evaluate

ROOT = Path(__file__).parent.parent
WEB, DATA = Path(__file__).parent / "web", ROOT / "data"
OLLAMA = "http://127.0.0.1:11434"
ID = re.compile(r"^[a-z0-9-]{6,40}$")


class Job:
    """One test running in its own thread. Events are kept, so a page can reconnect and catch up."""
    def __init__(self, kind: str):
        self.id = f"{kind}-{uuid.uuid4().hex[:10]}"
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.done = self.stop = False

    def emit(self, e: dict):
        if self.stop and e["type"] != "stopped":
            raise Cancelled()
        with self.cond:
            self.events.append(e)
            self.cond.notify_all()

    def finish(self):
        with self.cond:
            self.done = True
            self.cond.notify_all()


class State:
    model: ModelConfig | None = None
    jobs: dict[str, Job] = {}
    busy = threading.Lock()
    pages = ""


@contextlib.asynccontextmanager
async def life(_):
    if not State.pages:
        _, State.pages = serve()   # the fictional demo site, on its own local port
    yield


app = FastAPI(title="Blackout", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)


@app.middleware("http")
async def local_only(req: Request, call_next):
    """Other websites open in the same browser must not be able to use this app."""
    host = (req.headers.get("host") or "").rsplit(":", 1)[0]
    origin = req.headers.get("origin")
    if host not in ("127.0.0.1", "localhost", "testserver") or (origin and origin != f"http://{req.headers['host']}"):
        return JSONResponse({"detail": "This app only answers its own page."}, 403)
    if req.method == "POST" and "application/json" not in req.headers.get("content-type", ""):
        return JSONResponse({"detail": "Send JSON."}, 415)
    r = await call_next(req)
    r.headers["Cache-Control"] = "no-store"
    return r


# ---- what can be run

def task_info(s) -> dict:
    base = s.id.rsplit("_", 1)[0] if s.id.endswith(("_bad", "_good")) else s.id
    return {"id": s.id, "group": "several" if s.id.startswith("two_") else "journey" if s.demo else "fool" if s.id.startswith("neg_") else "barrier", "base": base,
            "fixed": s.id.endswith("_good"), "name": s.name, "about": s.about, "goal": s.goal}


def ollama_models() -> list[str]:
    try:
        return [m["name"] for m in httpx.get(f"{OLLAMA}/api/tags", timeout=1.5).json()["models"] if "embed" not in m["name"]]
    except Exception:
        return []


def current_model() -> dict | None:
    return {"model": State.model.model, "local": State.model.url.startswith(OLLAMA)} if State.model else None


@app.get("/api/setup")
def setup():
    return {"tasks": [task_info(s) for s in DEMO + S], "model": current_model()}


class ModelIn(BaseModel):
    provider: Literal["ollama", "gemini", "other"]
    model: str = Field(min_length=1, max_length=120)
    url: str = Field("", max_length=400)
    key: SecretStr = SecretStr("")


@app.get("/api/models")
def models():
    return {"ollama": ollama_models(), "current": current_model()}


@app.post("/api/model")
def set_model(m: ModelIn):
    url = {"ollama": f"{OLLAMA}/v1/chat/completions",
           "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"}.get(m.provider, m.url.strip())
    if not re.match(r"^https?://", url):
        raise HTTPException(422, "Enter the full address, starting with https://")
    if url.startswith("http://") and not re.match(r"^http://(127\.0\.0\.1|localhost)[:/]", url) and m.key.get_secret_value():
        raise HTTPException(422, "This address is not encrypted, so your key could be seen by others. Use https://")
    cfg = ModelConfig(url=url, model=m.model.strip(), key=m.key, timeout=180 if m.provider == "ollama" else 60)
    t0 = time.time()
    try:   # a small real decision, not just a ping
        t = ALL["name_good"].task("http://demo")
        a = LLMPolicy(t, Profile.KEYBOARD, config=cfg, on_wait=lambda s: None).decide(Observation(role="link", name="Help"), [])
    except PolicyError as e:
        raise HTTPException(400, str(e))
    State.model = cfg
    return {"current": current_model(), "seconds": round(time.time() - t0, 1), "first_action": a.kind, "reason": a.reason}


@app.delete("/api/model")
def forget_model():
    State.model = None
    return {"current": None}


# ---- running tests

class CustomStep(BaseModel):
    do: Literal["activate", "type", "hear"]
    label: str = Field(min_length=1, max_length=120)
    value: str = Field("", max_length=200)
    selector: str = Field("", max_length=300)


class CustomTask(BaseModel):
    url: str = Field(max_length=1000, pattern=r"^https?://")
    goal: str = Field(min_length=3, max_length=300)
    steps: list[CustomStep] = Field(min_length=1, max_length=8)
    success: Literal["address", "text"]
    success_value: str = Field(min_length=1, max_length=200)


class RunIn(BaseModel):
    task: str = ""
    custom: CustomTask | None = None
    profile: Profile = Profile.KEYBOARD
    agent: Literal["rule", "ai"] = "rule"


def policy_maker(agent: str, emit, made: list):
    if agent == "rule":
        return RulePolicy
    cfg = State.model
    if not cfg:
        raise HTTPException(409, "Connect an AI model first.")

    def make(task, profile):
        made.append(LLMPolicy(task, profile, config=cfg, on_wait=lambda s: emit({"type": "wait", "seconds": s})))
        return made[-1]
    make.__name__ = cfg.model
    return make


def build_task(r: RunIn) -> Task:
    if r.custom:
        c = r.custom
        v = json.dumps(c.success_value)
        js = f"location.href.includes({v})" if c.success == "address" else f"document.body.innerText.includes({v})"
        steps = [Step(do=s.do, label=s.label, value=s.value or (s.label if s.do == "hear" else ""), selector=s.selector) for s in c.steps]
        if any(s.do != "hear" and not s.selector for s in steps):
            raise HTTPException(422, "Each control needs its place on the page, so Blackout can check it with a mouse.")
        return Task(id="custom", url=c.url, goal=c.goal, steps=steps, success_js=js, external=True)
    if r.task not in ALL:
        raise HTTPException(404, "That task doesn't exist.")
    return ALL[r.task].task(State.pages)


def start(kind: str, work) -> Job:
    if not State.busy.acquire(blocking=False):
        raise HTTPException(409, "Another test is still running. Stop it or wait for it to finish.")
    job = Job(kind)
    State.jobs[job.id] = job
    for old in list(State.jobs)[:-20]:
        del State.jobs[old]

    def go():
        if sys.platform == "win32" and sys.version_info < (3, 14):   # the browser needs this kind of event loop
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        try:
            with sync_playwright() as p:
                br = launch(p)
                try:
                    work(job, br)
                finally:
                    br.close()
        except Cancelled:
            job.emit({"type": "stopped"})
        except Exception as e:
            job.stop = False
            msg = "The test browser is not installed. Run: python -m playwright install chromium" if "Executable doesn't exist" in str(e) \
                else f"The test could not run ({type(e).__name__})."
            job.emit({"type": "error", "detail": msg})
        finally:
            State.busy.release()   # first, so the next test can start as soon as this one says it has ended
            job.finish()
    threading.Thread(target=go, daemon=True).start()
    return job


@app.post("/api/runs")
def new_run(r: RunIn):
    task, made = build_task(r), []
    box: dict = {}
    make = policy_maker(r.agent, lambda e: box["job"].emit(e), made)

    def work(job: Job, br):
        box["job"] = job
        d = DATA / job.id
        t0 = time.time()
        case = evaluate(br, task, r.profile, make, shots=d / "shots", emit=job.emit)
        rec = {"id": job.id, "at": datetime.now().astimezone().isoformat(timespec="seconds"), "agent": r.agent,
               "seconds": round(time.time() - t0, 1), "tokens": sum(m.tokens for m in made), "calls": sum(m.calls for m in made),
               "case": case.model_dump(mode="json")}
        rec["case"]["environment"]["agent"] = make.__name__ if r.agent == "ai" else "Rule-based agent"
        job.emit({"type": "verdict", "record": {k: v for k, v in rec.items() if k != "case"}, "verdict": case.verdict.value, "why": case.why,
                  "cause": case.cause.model_dump() if case.cause else None,
                  "causes": [f.model_dump() for f in case.causes], "human": case.human_check})
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps({**rec, "events": job.events}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"id": start("run", work).id}


class BenchIn(BaseModel):
    agent: Literal["rule", "ai"] = "rule"
    quick: bool = False


QUICK = ("name_bad", "name_good", "live_bad", "trap_bad", "neg_agent_confused")


@app.post("/api/benchmark")
def new_benchmark(q: BenchIn):
    made, box = [], {}
    make = policy_maker(q.agent, lambda e: box["job"].emit(e), made)
    cases = [(s, p) for s in S for p in Profile if not q.quick or (s.id in QUICK and p == Profile.KEYBOARD)]

    def work(job: Job, br):
        box["job"] = job
        name = make.__name__ if q.agent == "ai" else "Rule-based agent"
        rows, t0 = [], time.time()
        job.emit({"type": "bench_start", "total": len(cases), "agent": name})
        for s, prof in cases:
            job.emit({"type": "bench_case", "id": s.id, "profile": prof.value})
            check = lambda e: job.emit(e) if job.stop else None   # lets Stop work inside a case
            c = evaluate(br, s.task(State.pages), prof, make, emit=check)
            got, want = [c.verdict.value, c.cause.kind if c.cause else None], list(getattr(s, prof.value))
            rows.append({"id": s.id, "profile": prof.value, "got": got, "want": want, "why": c.why,
                         "match": got == want or matches(s, got, q.agent == "ai")})
            job.emit({"type": "bench_row", **rows[-1]})
        barrier = lambda r, k: r[k][0] == "confirmed_barrier"
        out = {"agent": name, "at": datetime.now().astimezone().isoformat(timespec="seconds"), "quick": q.quick, "rows": rows,
               "total": len(rows), "matches": sum(r["match"] for r in rows),
               "planted": sum(barrier(r, "want") for r in rows), "found": sum(barrier(r, "want") and r["match"] for r in rows),
               "false": sum(barrier(r, "got") and not barrier(r, "want") for r in rows),
               "unclear": sum(r["got"][0] == "inconclusive" for r in rows),
               "seconds": round(time.time() - t0, 1), "tokens": sum(m.tokens for m in made), "calls": sum(m.calls for m in made)}
        DATA.mkdir(exist_ok=True)
        (DATA / f"benchmark-{q.agent}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        job.emit({"type": "bench_done", **{k: v for k, v in out.items() if k != "rows"}})
    return {"id": start("bench", work).id}


@app.get("/api/benchmark")
def last_benchmarks():
    return {a: json.loads(f.read_text(encoding="utf-8")) for a in ("rule", "ai") if (f := DATA / f"benchmark-{a}.json").exists()}


@app.post("/api/jobs/{jid}/stop")
def stop(jid: str):
    if job := State.jobs.get(jid):
        job.stop = True
    return {"ok": True}


@app.get("/api/jobs/{jid}/events")
def events(jid: str, req: Request):
    job = State.jobs.get(jid)
    if not job:
        raise HTTPException(404, "That test is no longer available.")
    n = int(req.headers.get("last-event-id", -1)) + 1

    def stream():
        i = n
        while True:
            with job.cond:
                if i >= len(job.events) and not job.done:
                    job.cond.wait(timeout=10)
                batch, done = job.events[i:], job.done
            for e in batch:
                yield f"id: {i}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                i += 1
            if done and i >= len(job.events):
                yield "event: end\ndata: {}\n\n"
                return
            if not batch:
                yield ": still running\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


# ---- saved results

def run_file(rid: str) -> Path:
    f = DATA / rid / "run.json"
    if not ID.match(rid) or not f.exists():
        raise HTTPException(404, "That result doesn't exist.")
    return f


@app.get("/api/runs")
def history():
    out = []
    for f in sorted(DATA.glob("run-*/run.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:30]:
        r = json.loads(f.read_text(encoding="utf-8"))
        c = r["case"]
        out.append({"id": r["id"], "at": r["at"], "goal": c["task"]["goal"], "task": c["task"]["id"], "profile": c["profile"],
                    "agent": c["environment"]["agent"], "verdict": c["verdict"], "human": c["human_check"]})
    return out


@app.get("/api/runs/{rid}")
def one(rid: str):
    return json.loads(run_file(rid).read_text(encoding="utf-8"))


@app.get("/api/runs/{rid}/shots/{row}/{name}")
def shot(rid: str, row: str, name: str):
    if not re.match(r"^(original|(repair|set)\d{1,2})$", row) or not re.match(r"^\d{2,3}\.jpg$", name):
        raise HTTPException(404)
    f = DATA / rid / "shots" / row / name
    if not ID.match(rid) or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


class Human(BaseModel):
    status: Literal["not_checked", "confirmed_with_screen_reader", "rejected"]


@app.post("/api/runs/{rid}/human")
def human(rid: str, h: Human):
    f = run_file(rid)
    r = json.loads(f.read_text(encoding="utf-8"))
    r["case"]["human_check"] = h.status
    f.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"human": h.status}


@app.get("/api/runs/{rid}/evidence")
def evidence(rid: str):
    r = json.loads(run_file(rid).read_text(encoding="utf-8"))
    r.pop("events", None)
    return Response(json.dumps(r, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="blackout-evidence-{rid}.json"'})


@app.get("/api/runs/{rid}/replay")
def replay(rid: str):
    from .export import page
    return HTMLResponse(page([rid]), headers={"Content-Disposition": f'attachment; filename="blackout-replay-{rid}.html"'})


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB))


def free_port(start: int = 8321) -> int:
    for port in range(start, start + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):
                return port
    raise SystemExit("No free port was found. Close other copies of Blackout and try again.")


def main():
    port = free_port()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    print(f"\n  Blackout is running at http://127.0.0.1:{port}\n  Close this window or press Ctrl+C to stop it.\n", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
