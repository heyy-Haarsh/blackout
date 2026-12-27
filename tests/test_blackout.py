import json
import httpx
import pytest
from playwright.sync_api import sync_playwright
from benchmark.run import serve
from benchmark.scenarios import S
from blackout.browser import launch
from blackout.models import Observation, Profile, Verdict
from blackout.policy import LLMPolicy, RulePolicy
from blackout.runner import run_once
from blackout.verdict import evaluate

BY = {s.id: s for s in S}


@pytest.fixture(scope="module")
def env():
    srv, base = serve()
    with sync_playwright() as p:
        b = launch(p)
        yield b, base
        b.close()
    srv.shutdown()


def test_observation_cannot_carry_visual_or_dom_data():
    assert set(Observation.model_fields) == {"page_title", "role", "name", "value", "states", "live"}
    with pytest.raises(ValueError):
        Observation(screenshot="x.png")


def test_confirmed_barrier_needs_repair_to_flip_the_result(env):
    c = evaluate(env[0], BY["name_bad"].task(env[1]), Profile.KEYBOARD, repeats=2)
    assert c.verdict == Verdict.CONFIRMED_BARRIER and c.cause.kind == "unnamed_control"
    assert all(r.status == "stuck" for r in c.runs) and all(r.status == "completed" for r in c.repaired_runs)
    assert c.human_check == "not_checked"


def test_same_page_differs_by_profile(env):
    t = BY["reach_bad"].task(env[1])
    assert evaluate(env[0], t, Profile.KEYBOARD, repeats=1).verdict == Verdict.CONFIRMED_BARRIER
    assert evaluate(env[0], t, Profile.READER, repeats=1).verdict == Verdict.COMPLETED


class Lost(RulePolicy):
    """An agent that never succeeds, even on a good page."""
    def decide(self, obs, history):
        a = super().decide(obs, history)
        return a if a.kind in ("tab", "next_item") else a.model_copy(update={"kind": "tab"})


@pytest.mark.parametrize("sid", ["name_good", "name_bad", "trap_bad"])
def test_useless_agent_never_blames_the_site(env, sid):
    assert evaluate(env[0], BY[sid].task(env[1]), Profile.KEYBOARD, Lost, repeats=1).verdict == Verdict.INCONCLUSIVE


def fake_llm(reply, seen):
    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}], "usage": {"total_tokens": 7}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def llm(reply, seen, monkeypatch):
    monkeypatch.setenv("BLACKOUT_LLM_URL", "http://model.test/v1/chat/completions")
    return lambda task, profile: LLMPolicy(task, profile, fake_llm(reply, seen))


def test_bad_model_output_is_inconclusive(env, monkeypatch):
    seen = []
    c = evaluate(env[0], BY["name_bad"].task(env[1]), Profile.KEYBOARD, llm("the site is broken!", seen, monkeypatch), repeats=1)
    assert c.verdict == Verdict.INCONCLUSIVE and len(seen) == 3


def test_model_never_receives_selectors_or_step_labels(env, monkeypatch):
    seen = []
    t = BY["reach_bad"].task(env[1])   # original page only: after a repair the model may rightly hear the button
    run_once(env[0], t, Profile.KEYBOARD, llm('{"kind":"tab"}', seen, monkeypatch)(t, Profile.KEYBOARD))
    assert seen
    sent = json.dumps(seen)
    assert "#start" not in sent and "selector" not in sent and "Start application" not in sent


def test_reader_actions_refused_in_keyboard_profile(env, monkeypatch):
    c = evaluate(env[0], BY["name_good"].task(env[1]), Profile.KEYBOARD, llm('{"kind":"activate_item"}', [], monkeypatch), repeats=1)
    assert c.runs[0].status == "tool_error" and c.verdict == Verdict.INCONCLUSIVE


def test_unreachable_page_is_not_a_barrier(env):
    t = BY["name_good"].task("http://127.0.0.1:1")
    assert evaluate(env[0], t, Profile.KEYBOARD, repeats=1).verdict == Verdict.INVALID_TASK


def test_done_without_the_answer_is_not_success(env, monkeypatch):
    t = BY["live_good"].task(env[1])
    replies = iter(['{"kind":"tab"}'] * 3 + ['{"kind":"enter"}', '{"kind":"done","text":"it worked"}'])
    client = httpx.Client(transport=httpx.MockTransport(
        lambda q: httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}}]})))
    monkeypatch.setenv("BLACKOUT_LLM_URL", "http://model.test/")
    r = run_once(env[0], t, Profile.KEYBOARD, LLMPolicy(t, Profile.KEYBOARD, client))
    assert r.status == "stuck"


def test_busy_model_is_retried_and_fenced_json_is_read(env, monkeypatch):
    monkeypatch.setattr("blackout.policy.time.sleep", lambda s: None)
    monkeypatch.setenv("BLACKOUT_LLM_URL", "http://model.test/")
    codes = iter([429, 503, 200])
    client = httpx.Client(transport=httpx.MockTransport(lambda q: httpx.Response(
        next(codes), json={"choices": [{"message": {"content": '```json\n{"kind":"tab"}\n```'}}]})))
    t = BY["name_good"].task(env[1])
    assert LLMPolicy(t, Profile.KEYBOARD, client).decide(Observation(), []).kind == "tab"


def test_agent_hears_what_a_field_contains(env):
    from benchmark.scenarios import ALL
    r = run_once(env[0], ALL["journey_good"].task(env[1]), Profile.KEYBOARD, RulePolicy(ALL["journey_good"].task(env[1]), Profile.KEYBOARD))
    said = [x.after.speech() for x in r.records]
    assert "Full name, textbox, blank" in said and "Full name, textbox, contains Asha Patil" in said and r.status == "completed"


class Stubborn(RulePolicy):
    def decide(self, obs, history):
        return super().decide(obs, history).model_copy(update={"kind": "enter"})


def test_repeating_agent_is_stopped_early(env):
    t = BY["name_good"].task(env[1])
    r = run_once(env[0], t, Profile.KEYBOARD, Stubborn(t, Profile.KEYBOARD))
    assert r.status == "stuck" and len(r.records) <= 5


def test_only_the_repairs_that_matter_are_reported(env, monkeypatch):
    """Three suspects, two needed: the harmless one must not be blamed."""
    from benchmark.scenarios import ALL
    from blackout import checks
    from blackout.models import Finding
    real = checks.inspect

    def with_harmless(br, task):
        return [Finding(kind="silent_update", step=1, fact="", repair=""), *real(br, task)]
    monkeypatch.setattr(checks, "inspect", with_harmless)
    monkeypatch.setattr(checks, "repair_js", lambda t, f, orig=checks.repair_js: "0" if f.kind == "silent_update" else orig(t, f))
    c = evaluate(env[0], ALL["two_bad"].task(env[1]), Profile.KEYBOARD, repeats=1)
    assert c.verdict == Verdict.CONFIRMED_BARRIER and [f.kind for f in c.causes] == ["unlabelled_field", "unnamed_control"]
