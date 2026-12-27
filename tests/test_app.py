"""The app: its API, its safety rules and its interface."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from blackout import server
from blackout.browser import launch
from blackout.export import page as export_page
from . import fake_ai

AXE = (Path(__file__).parent.parent / "vendor" / "axe.min.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    server.DATA = tmp_path_factory.mktemp("data")
    with TestClient(server.app) as c:
        yield c
    server.State.model = None


def finish(c, jid):
    out = []
    with c.stream("GET", f"/api/jobs/{jid}/events") as r:
        for line in r.iter_lines():
            if line.startswith('data: {"'):
                out.append(json.loads(line[6:]))
    return out


def run(c, **body):
    r = c.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"], finish(c, r.json()["id"])


def test_full_journey_finds_the_barrier_and_saves_evidence(api):
    rid, ev = run(api, task="journey_bad")
    v = ev[-1]
    assert v["verdict"] == "confirmed_barrier" and v["cause"]["kind"] == "unnamed_control"
    assert 'aria-label="Send application"' in v["cause"]["fix_code"] and "onclick" not in v["cause"]["html"]
    shot = next(e["shot"] for e in ev if e["type"] == "step" and e["shot"])
    assert api.get(f"/api/runs/{rid}/shots/{shot}").content[:2] == b"\xff\xd8"
    assert api.get("/api/runs").json()[0]["id"] == rid
    assert api.post(f"/api/runs/{rid}/human", json={"status": "rejected"}).json() == {"human": "rejected"}
    assert api.get(f"/api/runs/{rid}/evidence").json()["case"]["human_check"] == "rejected"


@pytest.mark.parametrize("profile", ["keyboard", "reader"])
def test_two_barriers_are_reported_together_when_no_single_repair_is_enough(api, profile):
    rid, ev = run(api, task="two_bad", profile=profile)
    assert [c["kind"] for c in ev[-1]["causes"]] == ["unlabelled_field", "unnamed_control"]
    ends = [(e["row"], e["status"]) for e in ev if e["type"] == "attempt_end"]
    assert {s for r, s in ends if r != "set0"} == {"stuck"} and [s for r, s in ends if r == "set0"] == ["completed"] * 3
    shot = next(e["shot"] for e in ev if e["type"] == "step" and e["row"] == "set0" and e["shot"])
    assert api.get(f"/api/runs/{rid}/shots/{shot}").status_code == 200
    assert run(api, task="two_good", profile=profile)[1][-1]["verdict"] == "completed"


@pytest.mark.parametrize("profile", ["keyboard", "reader"])
def test_fixed_journey_finishes(api, profile):
    assert run(api, task="journey_good", profile=profile)[1][-1]["verdict"] == "completed"


def test_ai_agent_runs_end_to_end_and_key_is_never_saved(api):
    srv, url, seen = fake_ai.start()
    r = api.post("/api/model", json={"provider": "other", "model": "stand-in", "url": url, "key": "sk-very-secret"})
    assert r.status_code == 200 and "sk-very-secret" not in r.text
    rid, ev = run(api, task="journey_bad", agent="ai")
    assert ev[-1]["verdict"] == "confirmed_barrier" and ev[-1]["record"]["calls"] > 5
    sent = json.dumps([b for _, b in seen])
    assert seen[0][0]["Authorization"] == "Bearer sk-very-secret"
    assert "#send" not in sent and "onclick" not in sent and "image" not in sent
    for f in server.DATA.rglob("*.json"):
        assert "sk-very-secret" not in f.read_text(encoding="utf-8")
    assert "sk-very-secret" not in json.dumps(ev)
    srv.shutdown()


def test_model_problems_are_explained(api):
    srv, url, _ = fake_ai.start(401)
    r = api.post("/api/model", json={"provider": "other", "model": "x", "url": url, "key": "bad"})
    assert r.status_code == 400 and "key was not accepted" in r.json()["detail"]
    srv.shutdown()
    r = api.post("/api/model", json={"provider": "other", "model": "x", "url": "http://example.com/v1", "key": "k"})
    assert r.status_code == 422 and "not encrypted" in r.json()["detail"]


def test_other_websites_cannot_use_the_app(api):
    assert api.get("/api/setup", headers={"host": "evil.example"}).status_code == 403
    assert api.post("/api/runs", json={"task": "name_bad"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert api.post("/api/runs", content="{}", headers={"content-type": "text/plain"}).status_code == 415


@pytest.mark.parametrize("path", ["/api/runs/..%2f..%2fetc", "/api/runs/run-0000000000/shots/original/..%2f1.jpg", "/api/runs/nope"])
def test_odd_paths_are_refused(api, path):
    assert api.get(path).status_code == 404


def test_only_one_test_at_a_time_and_stop_works(api):
    jid = api.post("/api/benchmark", json={}).json()["id"]
    assert api.post("/api/runs", json={"task": "name_bad"}).status_code == 409
    api.post(f"/api/jobs/{jid}/stop", json={})
    assert finish(api, jid)[-1]["type"] == "stopped"


class Outside(BaseHTTPRequestHandler):
    """Pretends to be someone else's website and records what it receives."""
    posts: list = []
    HTML = {"/": "<title>Home</title><a id=a href='/found'>Scholarships</a>", "/found": "<title>Scholarships</title><h1>Scholarships</h1>",
            "/login": "<input type=password><a id=a href='/found'>Scholarships</a>",
            "/step": "<title>Home</title><a id=a href='/login'>Scholarships</a>",
            "/form": "<form method=post action='/sent'><button id=a>Scholarships</button></form>"}

    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(self.HTML.get(self.path, "").encode())

    def do_POST(self):
        Outside.posts.append(self.path); self.send_response(200); self.end_headers(); self.wfile.write(b"<title>Scholarships</title>found")

    def log_message(self, *a): pass


def test_real_sites_are_read_only_and_logins_stop_the_test(api):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Outside)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    def custom(path):
        return run(api, custom={"url": base + path, "goal": "Open the scholarships page", "success": "address", "success_value": "/found",
                                "steps": [{"do": "activate", "label": "Scholarships", "selector": "#a"}]})[1][-1]
    assert custom("/")["verdict"] == "completed"
    login = custom("/login")
    assert login["verdict"] == "invalid_task" and "login" in login["why"]
    later = custom("/step")   # a login that only appears after the first step
    assert later["verdict"] == "invalid_task" and "login" in later["why"]
    assert custom("/form")["verdict"] == "invalid_task" and Outside.posts == []
    srv.shutdown()


@pytest.fixture(scope="module")
def ui(api):
    port = server.free_port(8400)
    s = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=s.run, daemon=True).start()
    while not s.started:
        time.sleep(.05)
    with sync_playwright() as p:
        b = launch(p)
        yield b, f"http://127.0.0.1:{port}"
        b.close()
    s.should_exit = True


def problems(pg):
    pg.evaluate(AXE)
    return pg.evaluate("axe.run().then(r => r.violations.map(v => v.id + ': ' + v.nodes[0].html.slice(0, 120)))")


@pytest.mark.parametrize("width", [1440, 390])
def test_interface_journey_by_keyboard_and_accessibility(ui, width):
    b, url = ui
    pg = b.new_page(viewport={"width": width, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(url)
    pg.wait_for_selector(".task")
    assert problems(pg) == []
    pg.focus("#go")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".tiles li")
    pg.focus("#skip")
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#verdict:not([hidden])", timeout=90000)
    assert "button with no name blocked" in pg.inner_text("#verdict h2")
    assert pg.locator(".route").count() == 2 and "null" not in pg.inner_text("#routes")
    pg.click(".tiles .bad button >> nth=0")
    assert pg.inner_text("#heard") == "Button, no name"
    pg.click("#reveal")
    assert pg.is_visible("#shot")
    assert problems(pg) == []
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for view in ("benchmark", "results", "model"):
        pg.goto(f"{url}/#{view}")
        pg.wait_for_timeout(300)
        assert problems(pg) == [], view
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), view
    assert errors == []
    pg.close()


def test_offline_replay_works_without_a_server(ui, api, tmp_path):
    rid, _ = run(api, task="name_bad")
    f = tmp_path / "replay.html"
    f.write_text(export_page([rid], data=server.DATA), encoding="utf-8")
    ctx = ui[0].new_context(offline=True)
    pg = ctx.new_page()
    pg.goto(f.as_uri())
    pg.click("#go")
    pg.wait_for_selector(".tiles li")
    pg.click("#skip")
    pg.wait_for_selector("#verdict:not([hidden])")
    assert "no name" in pg.inner_text("#verdict h2") and problems(pg) == []
    ctx.close()
