"""Writes evidence.json and a self-contained replay page for one case."""
from __future__ import annotations
import base64
import json
from pathlib import Path
from .models import CaseResult

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Blackout replay</title>
<style>:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;background:#000;color:#f2f2f2;font:18px/1.5 system-ui}
main{max-width:900px;margin:auto;padding:24px}h1{font-size:1.3rem;margin:0 0 4px}.sub{color:#b5b5b5;margin:0 0 20px}
#say{min-height:240px;display:flex;align-items:center;justify-content:center;text-align:center;font-size:2rem;line-height:1.3;border:1px solid #444;border-radius:8px;padding:24px}
#shot{display:none;width:100%;border-radius:8px;border:1px solid #444}button{font:inherit;background:#ffd23f;color:#000;border:0;border-radius:6px;padding:10px 18px;margin:16px 8px 16px 0;cursor:pointer}
button:focus-visible,summary:focus-visible{outline:3px solid #fff;outline-offset:3px}.v{border-left:4px solid #ffd23f;padding:4px 16px;margin:16px 0}#result{display:none}
li{margin:4px 0}code{color:#ffd23f}</style><main><h1 id="goal"></h1><p class="sub" id="meta"></p>
<div id="say">Press Play. The page stays hidden.</div><img id="shot" alt="Screenshot of the page after the last step">
<button id="play">Play original</button><button id="play2">Play repaired</button><button id="reveal">Reveal page and result</button>
<div id="result"><div class="v"><b id="verdict"></b><p id="why"></p></div><div id="cause"></div>
<p>This replay reads browser accessibility data aloud. It is not a recording of a real screen reader, and it does not reproduce a blind person's experience. Screen-reader check: <b id="human"></b>.</p></div>
<details><summary>Step log</summary><ol id="log"></ol></details></main><script>const D=__DATA__;
const $=i=>document.getElementById(i),T={confirmed_barrier:"Barrier confirmed by repair test",completed:"Task completed",inconclusive:"Inconclusive",invalid_task:"Task not valid"};
$("goal").textContent="Goal: "+D.goal;$("meta").textContent=D.meta;$("verdict").textContent=T[D.verdict];$("why").textContent=D.why;$("human").textContent=D.human;
if(D.cause){const a=document.createElement("p");a.textContent="Observed: "+D.cause.fact;const b=document.createElement("p");b.textContent="Temporary repair: "+D.cause.repair;$("cause").append(a,b)}
if(!D.repaired.length)$("play2").hidden=true;
for(const [k,s] of D.original){const l=document.createElement("li");l.textContent=k+" → "+s;$("log").append(l)}
let run=0;async function play(x){const me=++run;$("shot").style.display="none";$("say").style.display="flex";speechSynthesis.cancel();
for(const [k,s] of x){if(me!==run)return;$("say").textContent=s;await new Promise(r=>{let d=0;const f=()=>{if(!d){d=1;r()}};const u=new SpeechSynthesisUtterance(s);u.rate=1.25;u.onend=f;u.onerror=()=>setTimeout(f,900);speechSynthesis.speak(u);setTimeout(f,6000)})}
if(me===run)$("say").textContent=x===D.original&&D.verdict==="confirmed_barrier"?"Stuck.":x.length?"Done.":""}
$("play").onclick=()=>play(D.original);$("play2").onclick=()=>play(D.repaired);
$("reveal").onclick=()=>{run++;speechSynthesis.cancel();if(D.shot){$("shot").src=D.shot;$("shot").style.display="block";$("say").style.display="none"}$("result").style.display="block"};</script></html>"""


def write_report(c: CaseResult, d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "evidence.json").write_text(c.model_dump_json(indent=2))

    def lines(run):
        return [["start", run.start.speech()]] + [[r.action.kind, r.after.speech()] for r in run.records]
    shot = ""
    if c.runs and c.runs[0].records and (p := c.runs[0].records[-1].screenshot):
        shot = "data:image/png;base64," + base64.b64encode(Path(p).read_bytes()).decode()
    data = {"goal": c.task.goal, "meta": f"{c.task.url} · {c.profile.value} profile · {c.environment.get('browser', '')}",
            "verdict": c.verdict.value, "why": c.why, "human": c.human_check.replace("_", " "),
            "cause": c.cause.model_dump() if c.cause else None, "shot": shot,
            "original": lines(c.runs[0]) if c.runs else [], "repaired": lines(c.repaired_runs[0]) if c.repaired_runs else []}
    # "<" is escaped so page text can never break out of the script tag
    (d / "replay.html").write_text(PAGE.replace("__DATA__", json.dumps(data).replace("<", "\\u003c")))
