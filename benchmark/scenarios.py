"""Paired pages with known answers. Each pair differs only in the seeded problem."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from blackout.models import Step, Task

PAGES = Path(__file__).parent / "pages"
SHELL = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Asha Scholarship (demo)</title>
<style>*{{box-sizing:border-box}}body{{font:18px/1.5 system-ui,sans-serif;margin:0;color:#1d2733;background:#eef1f4}}
header{{background:#17324d;color:#fff;padding:16px 48px;display:flex;justify-content:space-between;align-items:center}}header b{{font-size:22px}}header span{{color:#c7d3df;font-size:15px}}
main{{max-width:680px;margin:28px auto;background:#fff;padding:28px 40px 36px;border:1px solid #d5dce3;border-radius:6px}}h1{{font-size:30px;margin:0 0 6px}}h2{{font-size:22px;margin:0 0 4px}}
label,.lab{{display:block;margin-top:14px;font-weight:600}}input{{font:inherit;padding:9px 12px;width:100%;border:1px solid #7b8794;border-radius:4px;margin-top:4px}}
button,.btn{{font:inherit;font-weight:600;display:inline-flex;align-items:center;min-height:46px;margin:20px 10px 0 0;padding:8px 22px;border:0;border-radius:4px;background:#0a6847;color:#fff;cursor:pointer}}
:focus-visible{{outline:4px solid #f2a900;outline-offset:3px}}a{{color:#0b4f8a}}[hidden]{{display:none!important}}#out{{font-weight:600}}</style>
<header><b>Asha Scholarship</b><span>Fictional demo site</span></header>
<main><h1>{title}</h1><p><a href="#help">Help</a> &nbsp; <a href="#contact">Contact</a></p>{body}</main></html>"""
SEND = "window.sent=true"
OUT = "document.getElementById('out').textContent='Application number 4821'"


@dataclass
class Scenario:
    id: str
    title: str
    body: str
    goal: str
    steps: list[Step]
    success: str
    # expected verdict and cause, per profile
    keyboard: tuple[str, str | None]
    reader: tuple[str, str | None]
    name: str = ""         # shown in the app
    about: str = ""
    demo: bool = False     # a longer demo task, not counted in the benchmark

    def write(self):
        PAGES.mkdir(exist_ok=True)
        (PAGES / f"{self.id}.html").write_text(SHELL.format(title=self.title, body=self.body), encoding="utf-8")

    def task(self, base: str) -> Task:
        return Task(id=self.id, url=f"{base}/{self.id}.html", goal=self.goal, steps=self.steps, success_js=self.success)


OK = ("completed", None)
def bar(k): return ("confirmed_barrier", k)
def act(label, sel): return Step(do="activate", label=label, selector=sel)

ICON = '<svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true"><path d="M2 2l16 8-16 8z" fill="#fff"/></svg>'
S: list[Scenario] = []      # the benchmark
DEMO: list[Scenario] = []   # full journeys for demonstrations
def add(id, title, body, goal, steps, success, keyboard=OK, reader=OK):
    S.append(Scenario(id, title, body, goal, steps, success, keyboard, reader))

g, st, ok = "Send the application", [act("Send application", "#send")], "window.sent===true"
add("name_bad", "Review and send", f'<button id="send" onclick="{SEND}">{ICON}</button>', g, st, ok, bar("unnamed_control"), bar("unnamed_control"))
add("name_good", "Review and send", f'<button id="send" aria-label="Send application" onclick="{SEND}">{ICON}</button>', g, st, ok)

g2 = "Enter the roll number and continue"
st2 = [Step(do="type", label="Roll number", value="MH-1042", selector="#roll"), act("Continue", "#go")]
ok2 = "window.roll==='MH-1042'"
go = "<button id=\"go\" onclick=\"window.roll=document.getElementById('roll').value\">Continue</button>"
add("label_bad", "Your details", f'<div class="lab">Roll number</div><input id="roll">{go}', g2, st2, ok2, bar("unlabelled_field"), bar("unlabelled_field"))
add("label_good", "Your details", f'<label for="roll">Roll number</label><input id="roll">{go}', g2, st2, ok2)

g3, st3, ok3 = "Start a new application", [act("Start application", "#start")], "window.sent===true"
add("reach_bad", "Apply", f'<div id="start" class="btn" onclick="{SEND}">Start application</div>', g3, st3, ok3, bar("keyboard_unreachable"), OK)
add("reach_good", "Apply", f'<button id="start" onclick="{SEND}">Start application</button>', g3, st3, ok3)

trap = """<div id="box" role="group" aria-label="Notice"><button id="n1">Read notice</button><button id="n2">Hear notice</button></div>"""
trapjs = """<script>const a=document.getElementById('n1'),b=document.getElementById('n2');
document.getElementById('box').addEventListener('keydown',e=>{if(e.key==='Tab'){e.preventDefault();(document.activeElement===a?b:a).focus()}})</script>"""
add("trap_bad", "Notice and apply", f'{trap}<button id="start" onclick="{SEND}">Start application</button>{trapjs}', g3, st3, ok3, bar("keyboard_trap"), OK)
add("trap_good", "Notice and apply", f'{trap}<button id="start" onclick="{SEND}">Start application</button>', g3, st3, ok3)

g4 = "Submit the form and find out the application number"
st4 = [act("Submit", "#sub"), Step(do="hear", label="Application number 4821", value="4821", selector="#out")]
ok4 = "document.getElementById('out').textContent.includes('4821')"
add("live_bad", "Submit", f'<button id="sub" onclick="{OUT}">Submit</button><p id="out"></p>', g4, st4, ok4, bar("silent_update"), OK)
add("live_good", "Submit", f'<button id="sub" onclick="{OUT}">Submit</button><p id="out" role="status"></p>', g4, st4, ok4)

# Traps for Blackout itself: none of these may be reported as an accessibility barrier.
add("neg_broken_for_all", "Apply", '<button id="start">Start application</button>', g3, st3, ok3, ("invalid_task", None), ("invalid_task", None))
add("neg_agent_confused", "Apply", f'<button id="start" onclick="{SEND}">Proceed</button>', g3, st3, ok3, ("inconclusive", None), ("inconclusive", None))
add("neg_problem_off_path", "Apply", f'<button id="x">{ICON}</button><button id="start" onclick="{SEND}">Start application</button>', g3, st3, ok3)

FLOW = """<section id="p1"><h2>Your details</h2><label for="fn">Full name</label><input id="fn" autocomplete="off"><label for="rn">Roll number</label><input id="rn" autocomplete="off">
<button id="next" onclick="document.getElementById('p1').hidden=true;document.getElementById('p2').hidden=false;document.getElementById('h2').focus()">Continue</button></section>
<section id="p2" hidden><h2 id="h2" tabindex="-1">Review and send</h2><p>Check your details, then send your application.</p>
<button id="back" onclick="document.getElementById('p2').hidden=true;document.getElementById('p1').hidden=false">Go back</button>%s<p id="out" role="status"></p></section>"""
DONE = "window.sent=document.getElementById('fn').value+'|'+document.getElementById('rn').value;" + OUT
JG = "Apply for the scholarship as Asha Patil with roll number MH-1042, send the application, and find out the application number"
JS = [Step(do="type", label="Full name", value="Asha Patil", selector="#fn"), Step(do="type", label="Roll number", value="MH-1042", selector="#rn"),
      act("Continue", "#next"), act("Send application", "#send"), Step(do="hear", label="Application number 4821", value="4821", selector="#out")]
JOK = "window.sent==='Asha Patil|MH-1042'"
for sid, attr, exp in (("journey_bad", "", bar("unnamed_control")), ("journey_good", ' aria-label="Send application"', OK)):
    DEMO.append(Scenario(sid, "Apply for a scholarship", FLOW % f'<button id="send"{attr} onclick="{DONE}">{ICON}</button>', JG, JS, JOK, exp, exp, demo=True))

# Two barriers on one path: no single repair is enough, so Blackout must find the pair.
T2 = [Step(do="type", label="Roll number", value="MH-1042", selector="#roll"), act("Send application", "#send")]
for sid, field, attr, exp in (("two_bad", '<div class="lab">Roll number</div><input id="roll">', "", bar("unlabelled_field")),
                              ("two_good", '<label for="roll">Roll number</label><input id="roll">', ' aria-label="Send application"', OK)):
    DEMO.append(Scenario(sid, "Your details", f"""{field}<button id="send"{attr} onclick="window.roll=document.getElementById('roll').value">{ICON}</button>""",
                         "Enter roll number MH-1042 and send the application", T2, ok2, exp, exp, demo=True))

NAMES = {"journey": ("Apply for a scholarship", "A two-page form with an icon-only send button"),
         "name": ("Send button with no name", "The button only has an icon"),
         "label": ("Field with no label", "The label is visible but not connected"),
         "reach": ("Button the keyboard can't reach", "It only looks like a button"),
         "trap": ("Keyboard trap", "Focus can't leave the notice"),
         "live": ("Silent confirmation", "The result appears without being announced"),
         "two": ("Two barriers on one form", "Fixing only one isn't enough"),
         "neg_broken_for_all": ("Button that is broken for everyone", "Not an accessibility problem"),
         "neg_agent_confused": ("Button with unexpected wording", "Works, but may confuse the agent"),
         "neg_problem_off_path": ("Problem that isn't in the way", "An unrelated button has no name")}
for x in S + DEMO:
    x.name, x.about = NAMES.get(x.id) or NAMES[x.id.rsplit("_", 1)[0]]
ALL = {x.id: x for x in DEMO + S}
