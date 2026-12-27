"use strict";
(() => {
const REC = window.BLACKOUT || null;          // set only in the recorded, offline page
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e && k !== "list" ? e[k] = v : e.setAttribute(k, v);
  e.append(...kids.filter(k => k != null)); return e; };
const say = t => { $("status").textContent = t; };
const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } } };

async function api(path, body, method) {
  let r;
  try {
    r = await fetch(path, body || method ? { method: method || "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined } : {});
  } catch { throw new Error("Blackout isn't running. Start it again with start.bat, then reload this page."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "Some of the details aren't valid. Check them and try again.");
  return d;
}
function listen(id, onEvent) {
  return new Promise(done => {
    const s = new EventSource(`/api/jobs/${id}/events`);
    s.onmessage = m => onEvent(JSON.parse(m.data));
    s.addEventListener("end", () => { s.close(); done(); });
    s.onerror = () => { if (s.readyState === 2) { onEvent({ type: "error", detail: "The connection to Blackout was lost." }); done(); } };
  });
}

/* ---- wording ---- */
const KEY = { tab: "Tab", shift_tab: "Shift + Tab", enter: "Enter", space: "Space", escape: "Escape", arrow_down: "Down arrow", arrow_up: "Up arrow", next_item: "Next item", activate_item: "Use item" };
const HEAD = { unnamed_control: "A button with no name blocked this task", unlabelled_field: "A field with no label blocked this task",
  keyboard_unreachable: "The keyboard can't reach a control this task needs", keyboard_trap: "Focus gets trapped before the task can be finished",
  silent_update: "The result appears, but it isn't announced" };
const KIND = { unnamed_control: "No name", unlabelled_field: "No label", keyboard_unreachable: "Can't be reached", keyboard_trap: "Keyboard trap", silent_update: "Not announced" };
const RESULT = { confirmed_barrier: "Barrier found", completed: "Finished", inconclusive: "Inconclusive", invalid_task: "Not a valid test" };
const COUNT = n => ["no", "one", "two", "three", "four", "five", "six", "seven", "eight"][n] || String(n);
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
function heard(speech) {              // splits "Save, button. Announced: Saved"
  const [main, ...live] = speech.split(". Announced: ");
  const text = live.length ? live[live.length - 1] : main;
  return { big: cap(text), live: live.length > 0, short: cap(live.length ? live[live.length - 1] : main.replace(/, (link|button|textbox|text|heading).*/, "").replace("nothing focused", "Nothing focused")),
    bad: /no name/.test(main) && !live.length };
}

/* ---- tactile tiles: bars mean keep going, dots mean stop ---- */
const NS = "http://www.w3.org/2000/svg";
function tile(kind) {
  const s = document.createElementNS(NS, "svg"); s.setAttribute("viewBox", "0 0 96 52"); s.setAttribute("aria-hidden", "true");
  const add = (n, a, c) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); e.setAttribute("class", c); s.append(e); };
  add("rect", { width: 96, height: 52 }, "tile");
  if (kind === "stop") for (let y = 0; y < 3; y++) for (let x = 0; x < 6; x++) add("circle", { cx: 10.5 + x * 15, cy: 11 + y * 15, r: 4.8 }, "groove");
  else if (kind === "act") add("rect", { x: 22, y: 11, width: 52, height: 30, rx: 5 }, "groove");
  else for (let y = 0; y < 3; y++) add("rect", { x: 7, y: 8 + y * 14, width: 82, height: 7, rx: 3.5 }, "groove");
  add("rect", { x: 0, y: 0, width: 96, height: 52 }, "edge");
  return s;
}

/* ---- one run on screen ---- */
let run = null, setup = { tasks: [], model: null }, soundOn = store.get("sound") !== "off", revealed = false, playing = null;
const sleep = ms => new Promise(r => setTimeout(r, ms));

class Run {
  constructor(id, goal, shotUrl) { Object.assign(this, { id, goal, shotUrl, queue: [], rows: {}, fast: false, over: false, cur: null, wake: null }); }
  push(e) { this.queue.push(e); this.wake?.(); }
  end() { this.over = true; this.wake?.(); }
  async play() {
    for (;;) {
      if (run !== this) return;
      const e = this.queue.shift();
      if (!e) { if (this.over) return; await new Promise(r => this.wake = r); this.wake = null; continue; }
      await this.show(e);
    }
  }
  async show(e) {
    if (e.type === "phase") phase(e.phase);
    else if (e.type === "mouse") note("mouse", e.ok ? "Works" : "Doesn't work");
    else if (e.type === "attempt") this.attempt(e);
    else if (e.type === "step") await this.step(e);
    else if (e.type === "attempt_end") await this.attemptEnd(e);
    else if (e.type === "findings") { this.findings = e.findings; note("checks", e.findings.length ? `${e.findings.length} problem${e.findings.length > 1 ? "s" : ""} found` : "Nothing found"); await this.pause(700); }
    else if (e.type === "wait") $("sub").textContent = `The AI service is busy. Trying again in ${e.seconds} seconds.`;
    else if (e.type === "verdict") verdict(this, e);
    else if (e.type === "stopped") halt("Test stopped", "Run it again when you're ready.");
    else if (e.type === "error") halt("The test couldn't run", e.detail);
  }
  pause(ms) { return this.fast ? null : sleep(ms); }
  attempt(e) {
    if (!this.rows[e.row]) {
      const head = el("div", { className: "route-head" }), ol = el("ol", { className: "tiles" });
      const fixes = e.row === "original" ? [] : e.fixes || [+e.row.slice(6)], f = fixes.map(k => this.findings?.[k]).filter(Boolean);
      const result = el("p");
      head.append(el("h2", {}, !fixes.length ? "Original page" : `After ${COUNT(fixes.length)} repair${fixes.length > 1 ? "s together" : ""}`), ...(f.length ? [el("p", {}, f.map(x => x.repair).join(" "))] : []), result);
      $("routes").append(el("section", { className: "route" }, head, ol));
      this.rows[e.row] = { ol, result, steps: [], ends: [], of: e.of };
    }
    const label = e.row === "original" ? "Original page" : "Repaired page";
    $("where").textContent = `${label}, attempt ${e.n} of ${e.of}`;
  }
  async step(e) {
    const row = this.rows[e.row], first = e.attempt === 1;
    if (!first) { if (!this.fast) { paint(this, e); await sleep(55); } return; }
    if (e.n === 0) { paint(this, e); await this.pause(500); return; }
    const h = heard(e.speech), pressed = ["enter", "space", "activate_item", "type"].includes(e.action);
    const b = el("button", { type: "button" }, tile(pressed ? "act" : "go"), el("span", {}, e.action === "type" ? `Typed “${e.text}”` : h.short));
    b.setAttribute("aria-label", `Step ${e.n}. ${e.action === "type" ? `Typed ${e.text}` : KEY[e.action]}. Heard: ${h.big}`);
    b.onclick = () => { if (playing === this && !this.done) return; paint(this, e); };
    const li = el("li", h.bad ? { className: "bad" } : {}, b);
    row.ol.append(li); row.steps.push({ e, li, b }); e.b = b;
    paint(this, e); if (!this.fast) await voice(h.big, 620);
  }
  async attemptEnd(e) {
    const row = this.rows[e.row], ok = e.status === "completed"; row.ends.push(e.status);
    if (e.n === 1) {
      const last = row.steps[row.steps.length - 1];
      if (last && !ok) last.b.firstChild.replaceWith(tile("stop"));
      if (last && !ok) last.li.className = "bad";
      if (!ok) { $("stage").classList.add("stuck"); $("heard").textContent = e.status === "tool_error" ? "The agent stopped" : "Stuck"; $("sub").textContent = cap(e.detail) + "."; $("key").textContent = ""; if (!this.fast) await voice(e.status === "tool_error" ? "The agent stopped" : "Stuck", 1100); }
      else { $("heard").textContent = "Finished"; $("sub").textContent = "The agent met the goal without seeing the page."; $("key").textContent = ""; if (!this.fast) await voice("Finished", 1100); }
      $("stage").classList.remove("stuck");
    }
    const good = row.ends.filter(s => s === "completed").length;
    row.result.textContent = `Finished ${good} of ${row.ends.length} attempt${row.ends.length > 1 ? "s" : ""}`;
    row.result.className = good === row.ends.length ? "end-completed" : "end-stuck";
    note(e.row === "original" ? "attempts" : "repair", `Finished ${good} of ${row.ends.length}`);
  }
}
function paint(r, e) {
  r.cur = e; const h = heard(e.speech);
  $("stage").classList.remove("idle"); $("stage").classList.toggle("alarm", h.bad);
  $("heard").textContent = h.big; $("sub").textContent = e.reason && r.ai ? `The agent's reason: ${e.reason}` : "";
  $("key").replaceChildren(...(e.action === "start" ? ["The page has opened"] : e.action === "type" ? ["Typed", el("kbd", {}, e.text)] : ["Pressed", el("kbd", {}, KEY[e.action])]));
  for (const x of document.querySelectorAll(".tiles [aria-current]")) x.removeAttribute("aria-current");
  e.b?.setAttribute("aria-current", "step");
  if (e.shot) { r.pic = e; $("reveal").disabled = false; picture(); }
}
function picture() {
  const show = revealed && run?.pic; $("picture").hidden = !show; $("stage").classList.toggle("revealed", !!show);
  $("reveal").setAttribute("aria-pressed", String(revealed)); $("reveal").textContent = revealed ? "Hide the page" : "Reveal the page";
  if (!show) return;
  const { shot, rect, speech } = run.pic, img = $("shot"), W = $("stage").clientWidth, top = document.querySelector(".stage-top").offsetHeight,
    room = $("stage").clientHeight - top - document.querySelector(".heard").offsetHeight - document.querySelector(".stage-foot").offsetHeight;
  img.src = run.shotUrl(shot); img.alt = `Picture of the page while the agent heard: ${heard(speech).big}`;
  const s = Math.min(W / 1000, 1.05), w = 1000 * s, x = (W - w) / 2, full = 700 * s;
  const y = rect ? Math.min(0, Math.max(room - full, room / 2 - (rect[1] + rect[3] / 2) * s)) : 0;
  Object.assign(img.style, { width: w + "px", height: full + "px", left: x + "px", top: top + y + "px" });
  $("spot").hidden = !rect;
  if (rect) Object.assign($("spot").style, { left: x + rect[0] * s - 9 + "px", top: top + y + rect[1] * s - 9 + "px", width: rect[2] * s + 18 + "px", height: rect[3] * s + 18 + "px" });
}
function voice(text, least) {
  const wait = sleep(least);
  if (!soundOn || !window.speechSynthesis) return wait;
  return Promise.all([wait, new Promise(r => {
    const u = new SpeechSynthesisUtterance(text); u.lang = "en-IN"; u.rate = 1.2; u.onend = u.onerror = r; setTimeout(r, 900 + text.length * 90);
    speechSynthesis.cancel(); speechSynthesis.speak(u);
  })]);
}
const ORDER = ["mouse", "attempts", "checks", "repair", "verdict"];
function phase(p) { for (const li of $("phases").children) { const d = ORDER.indexOf(li.dataset.p) - ORDER.indexOf(p); li.className = d < 0 ? (li.lastChild.textContent ? "past" : "") : d ? "" : "now"; li.toggleAttribute("aria-current", !d); } }
function note(p, t) { $("phases").querySelector(`[data-p=${p}] span`).textContent = t; }
function halt(big, small) {
  $("stage").classList.remove("idle", "alarm"); $("heard").textContent = big; $("sub").textContent = small; $("key").textContent = ""; $("where").textContent = ""; say(`${big}. ${small}`); finishUi(); }
function finishUi() { $("skip").hidden = $("stop").hidden = true; $("go").disabled = false; if (run) run.done = true; }

function codeBlock(code, before) {
  const pre = el("pre", { className: "code", tabIndex: 0 });
  // highlight only what the suggestion adds
  if (before && code.endsWith(before) && code !== before) { pre.append(el("mark", {}, code.slice(0, -before.length).trimEnd()), "\n" + before); return pre; }
  if (before && code !== before) { let a = 0, b = 0; while (code[a] === before[a] && a < before.length) a++; while (code[code.length - 1 - b] === before[before.length - 1 - b] && b < before.length - a) b++;
    if (a + b >= before.length * .6) { pre.append(code.slice(0, a), el("mark", {}, code.slice(a, code.length - b)), code.slice(code.length - b)); return pre; } }
  pre.textContent = code; return pre;
}
function verdict(r, e) {
  phase("verdict"); note("verdict", RESULT[e.verdict]); $("where").textContent = ""; $("stage").classList.remove("alarm");
  const v = $("verdict"), c = e.cause, all = e.causes?.length ? e.causes : c ? [c] : [], many = all.length > 1; v.className = `verdict ${e.verdict}`; v.hidden = false;
  const h = many ? `${cap(COUNT(all.length))} problems together blocked this task` : c ? HEAD[c.kind] : { completed: "This task can be finished without seeing the page", inconclusive: "Inconclusive, so the page isn't blamed", invalid_task: "This can't be used as an accessibility test" }[e.verdict];
  v.replaceChildren(el("h2", {}, h), el("p", {}, e.why));
  for (const [i, f] of all.entries()) {
    const nth = many ? `Problem ${i + 1}: ` : "";
    const left = el("div", {}, el("h3", {}, many ? `${nth}${KIND[f.kind].toLowerCase()}` : "What the code checks found"), el("p", {}, f.fact)), right = el("div", {}, el("h3", {}, "What to change"), el("p", {}, f.fix_note));
    if (f.html) left.append(codeBlock(f.html)); if (f.fix_code) right.append(codeBlock(f.fix_code, f.html));
    v.append(el("div", { className: "cols" }, left, right));
  }
  if (e.verdict === "completed") v.append(el("p", {}, "This covers one task and one way of moving. It doesn't mean the whole page is accessible."));
  const foot = el("div", { className: "foot" });
  if (!REC) {
    const s = el("select", { id: "human" }, ...[["not_checked", "Not checked yet"], ["confirmed_with_screen_reader", "Confirmed with a screen reader"], ["rejected", "Checked, and this result is wrong"]].map(([value, t]) => el("option", { value }, t)));
    s.value = e.human; s.onchange = () => api(`/api/runs/${r.id}/human`, { status: s.value }).then(() => say("Saved"), x => say(x.message));
    foot.append(el("div", {}, el("label", { htmlFor: "human" }, "Check by a person"), s),
      el("div", { className: "acts" }, el("a", { className: "btn", href: `/api/runs/${r.id}/evidence`, download: "" }, "Download evidence"), el("a", { className: "btn", href: `/api/runs/${r.id}/replay`, download: "" }, "Download replay")));
  } else if (!REC.hosted) {
    const b = el("button", { type: "button" }, "Download evidence");
    b.onclick = () => { const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(r.record, null, 2)], { type: "application/json" })), download: `blackout-evidence-${r.id}.json` }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
    foot.append(b);
  }
  if (foot.children.length) v.append(foot);
  const m = e.record || {}, bits = [`Tested in Chromium in ${m.seconds} seconds.`, m.calls ? `The AI model made ${m.calls} decisions using ${m.tokens.toLocaleString("en-IN")} tokens.` : ""];
  v.append(el("p", { className: "meta" }, bits.filter(Boolean).join(" ") + " Announcements come from browser accessibility data. This isn't a real screen reader and doesn't recreate being blind."));
  const last = r.rows.repair0 || r.rows.original;
  $("heard").textContent = c ? `${cap(COUNT(all.length))} repair${many ? "s" : ""} changed the result` : h; $("sub").textContent = last ? "Select any tile to go back to that step." : ""; $("key").textContent = "";
  say(`Result: ${h}. ${e.why}`); finishUi();
  if (!r.fast || r.skipped) v.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
}

/* ---- starting a run ---- */
function clear(goal) {
  window.speechSynthesis?.cancel(); $("routes").replaceChildren(); $("verdict").hidden = true; $("goal").textContent = `Goal: ${goal}`; $("where").textContent = "";
  $("heard").textContent = "Checking the task"; $("sub").textContent = "First, Blackout makes sure it works with a mouse."; $("key").textContent = ""; $("stage").className = "stage"; revealed = false; $("reveal").disabled = true;
  for (const li of $("phases").children) { li.className = ""; li.lastChild.textContent = ""; }
}
function begin(r, live) {
  run = playing = r; clear(r.goal); picture(); $("go").disabled = live; $("skip").hidden = false; $("stop").hidden = !live; r.play();
  if (innerWidth <= 980) $("stage").scrollIntoView({ block: "start" });
}
const chosen = () => { const base = document.querySelector("[name=task]:checked")?.value, all = setup.tasks.filter(t => t.base === base); return all.find(t => t.fixed === $("fixed").checked) || all[0]; };
const recorded = (task, profile) => REC.runs.find(r => r.task === task && r.profile === profile);
async function launch(body, goal, ai) {
  const { id } = await api("/api/runs", body);
  const r = new Run(id, goal, s => `/api/runs/${id}/shots/${s}`); r.ai = ai; begin(r, true);
  listen(id, e => r.push(e)).then(() => r.end());
}
$("setup").onsubmit = async ev => {
  ev.preventDefault(); const t = chosen(), profile = document.querySelector("[name=profile]:checked").value, agent = $("agent").value;
  if (REC) return openSaved(recorded(t.id, profile), false);
  try { $("go").disabled = true; await launch({ task: t.id, profile, agent }, t.goal, agent === "ai"); } catch (x) { halt("The test couldn't start", x.message); }
};
function openSaved(s, fast) {
  const c = s.case || s.record.case, r = new Run(s.id, c.task.goal, REC ? k => REC.shots[k] : k => `/api/runs/${s.id}/shots/${k}`);
  r.record = s.record; r.ai = s.agent === "ai"; r.fast = fast; begin(r, false);
  for (const e of s.events) r.push(e.type === "verdict" ? { ...e, human: c.human_check } : { ...e }); r.end();
}
$("skip").onclick = () => { if (run) { run.fast = run.skipped = true; window.speechSynthesis?.cancel(); $("skip").hidden = true; } };
$("stop").onclick = () => { api(`/api/jobs/${run.id}/stop`, {}); run.fast = true; $("sub").textContent = "Stopping after this step."; };
$("reveal").onclick = () => { revealed = !revealed; picture(); picture(); };
function sound() { $("sound").textContent = soundOn ? "Sound on" : "Sound off"; $("sound").setAttribute("aria-pressed", String(soundOn)); }
$("sound").onclick = () => { soundOn = !soundOn; store.set("sound", soundOn ? "on" : "off"); if (!soundOn) window.speechSynthesis?.cancel(); sound(); };
addEventListener("resize", () => revealed && picture());

/* ---- task list ---- */
function drawTasks() {
  const groups = [["journey", "Full journey"], ["barrier", "One barrier at a time"], ["fool", "Try to fool Blackout"], ["several", "More than one barrier"], ["custom", "Your page"]], box = $("tasks"); box.replaceChildren();
  let first = true;
  for (const [g, name] of groups) {
    const list = setup.tasks.filter(t => t.group === g), bases = [...new Set(list.map(t => t.base))]; if (!bases.length) continue;
    box.append(el("h3", {}, name));
    for (const b of bases) { const t = list.find(x => x.base === b);
      const i = el("input", { type: "radio", name: "task", value: b, checked: first }); first = false; i.onchange = picked;
      box.append(el("label", { className: "task" }, i, el("span", {}, el("span", {}, t.name), el("small", {}, t.about)))); }
  }
  picked();
}
function picked() { const base = document.querySelector("[name=task]:checked").value, pair = setup.tasks.filter(t => t.base === base).length > 1;
  $("fixed-row").hidden = !pair; if (!pair) $("fixed").checked = false;
  if (!run) $("goal").textContent = `Goal: ${chosen().goal}`; }
$("fixed").onchange = picked;
function drawAgents() { for (const id of ["agent", "bench-agent"]) { const s = $(id), keep = s.value; s.replaceChildren(el("option", { value: "rule" }, "Rule-based agent"));
  if (setup.model) s.append(el("option", { value: "ai" }, `AI: ${setup.model.model}`)); s.value = setup.model && keep === "ai" ? "ai" : "rule"; } }

/* ---- your own page ---- */
function addStep() {
  const n = $("o-steps").children.length + 1; if (n > 8) return;
  const k = el("select", {}, el("option", { value: "activate" }, "Press"), el("option", { value: "type" }, "Fill in"), el("option", { value: "hear" }, "Find the text"));
  const a = el("input", { required: true, placeholder: "Its name on the page" }), b = el("input", { placeholder: "CSS selector, like #apply", spellcheck: false }), v = el("input", { placeholder: "Text to type" });
  const lab = (t, x) => el("label", {}, t, x), vl = lab("Text to type", v), row = el("div", { className: "ostep" }, lab(`Step ${n}`, k), lab("Name or text", a), lab("Place on the page", b));
  vl.hidden = true; row.append(vl); k.onchange = () => { vl.hidden = k.value !== "type"; b.parentElement.hidden = k.value === "hear"; };
  row.read = () => ({ do: k.value, label: a.value.trim(), selector: k.value === "hear" ? "" : b.value.trim(), value: k.value === "type" ? v.value : "" }); $("o-steps").append(row);
}
$("own").onclick = () => { if (!$("o-steps").children.length) addStep(); $("o-msg").textContent = ""; $("own-dialog").showModal(); };
$("o-add").onclick = addStep; $("o-cancel").onclick = () => $("own-dialog").close();
$("own-form").onsubmit = async ev => {
  ev.preventDefault(); const agent = $("agent").value, goal = $("o-goal").value.trim();
  try { await launch({ profile: document.querySelector("[name=profile]:checked").value, agent, custom: { url: $("o-url").value.trim(), goal, steps: [...$("o-steps").children].map(r => r.read()), success: $("o-kind").value, success_value: $("o-value").value.trim() } }, goal, agent === "ai"); $("own-dialog").close(); }
  catch (x) { $("o-msg").textContent = x.message; }
};

/* ---- benchmark ---- */
let bench = {}, benchJob = null;
const cellText = r => r.got[1] ? `${RESULT[r.got[0]]}: ${KIND[r.got[1]].toLowerCase()}` : RESULT[r.got[0]];
function drawBench(rows, sum, now) {
  const names = setup.bench || setup.tasks.filter(t => t.group !== "journey"), find = (id, p) => rows.find(r => r.id === id && r.profile === p);
  const cell = (id, p) => { const r = find(id, p); if (!r) return el("td", {}, now && now.id === id && now.profile === p ? "Testing" : "Not tested"); const td = el("td", { className: `r-${r.got[0]}` }, cellText(r)); if (!r.match) td.append(el("span", { className: "miss" }, `Expected: ${RESULT[r.want[0]].toLowerCase()}`)); return td; };
  const body = el("tbody"), sect = (title, f) => { const l = names.filter(f); if (!l.length) return; body.append(el("tr", { className: "group" }, el("th", { colSpan: 3 }, title)));
    for (const t of l) body.append(el("tr", {}, el("th", { scope: "row" }, el("b", {}, t.name), t.fixed ? "Fixed page" : t.about), cell(t.id, "keyboard"), cell(t.id, "reader"))); };
  sect("Pages with a planted barrier", t => t.group === "barrier" && !t.fixed); sect("The same pages, fixed", t => t.group === "barrier" && t.fixed); sect("Pages that try to fool Blackout", t => t.group === "fool");
  $("bench-out").replaceChildren(el("div", { className: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Page", "Keyboard only", "Item by item"].map(h => el("th", { scope: "col" }, h)))), body)));
  $("bench-sum").replaceChildren(...(sum ? [el("p", {}, `${sum.matches} of ${sum.total} tests gave the expected answer, with ${sum.false || "no"} false barrier report${sum.false === 1 ? "" : "s"}.`),
    el("p", {}, `${sum.found} of ${sum.planted} planted barriers were found. ${sum.agent}, ${sum.seconds} seconds${sum.calls ? `, ${sum.calls} AI decisions` : ""}. These pages were made alongside the tool, so this checks that the method works. It isn't accuracy on real websites.`)] : now ? [el("p", {}, `Test ${rows.length + 1} of ${now.total}`)] : []));
}
function showBench() { const b = bench[REC ? "rule" : $("bench-agent").value]; b ? drawBench(b.rows, b) : drawBench([], null, null); if (!b) $("bench-sum").replaceChildren(el("p", {}, "No results yet for this agent.")); }
$("bench-agent").onchange = showBench;
$("bench-go").onclick = async () => {
  const agent = $("bench-agent").value;
  try { benchJob = (await api("/api/benchmark", { agent, quick: $("bench-quick").checked })).id; } catch (x) { $("bench-sum").replaceChildren(el("p", {}, x.message)); return; }
  $("bench-go").disabled = true; $("bench-stop").hidden = false; const rows = []; let total = 0;
  await listen(benchJob, e => {
    if (e.type === "bench_start") total = e.total; else if (e.type === "bench_case") drawBench(rows, null, { ...e, total }); else if (e.type === "bench_row") rows.push(e);
    else if (e.type === "bench_done") { bench[agent] = { ...e, rows }; drawBench(rows, e); say(`Benchmark finished. ${e.matches} of ${e.total} as expected.`); }
    else if (e.type === "error" || e.type === "stopped") $("bench-sum").replaceChildren(el("p", {}, e.detail || "Benchmark stopped."));
  });
  $("bench-go").disabled = false; $("bench-stop").hidden = true;
};
$("bench-stop").onclick = () => { api(`/api/jobs/${benchJob}/stop`, {}); say("Stopping"); };

/* ---- saved results ---- */
async function showHistory() {
  const box = $("history"); let list; try { list = await api("/api/runs"); } catch (x) { box.replaceChildren(el("p", { className: "empty" }, x.message)); return; }
  if (!list.length) { box.replaceChildren(el("p", { className: "empty" }, "Nothing here yet. ", el("a", { href: "#run" }, "Run a test"), " and it will be saved automatically.")); return; }
  const body = el("tbody");
  for (const r of list) { const b = el("button", { type: "button" }, "Open"); b.setAttribute("aria-label", `Open: ${r.goal}`);
    b.onclick = async () => { const s = await api(`/api/runs/${r.id}`); location.hash = "run"; openSaved(s, true); };
    body.append(el("tr", {}, el("th", { scope: "row" }, el("b", {}, r.goal), `${new Date(r.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}, ${r.agent}`), el("td", { className: `r-${r.verdict}` }, RESULT[r.verdict]), el("td", {}, { not_checked: "Not checked", confirmed_with_screen_reader: "Confirmed", rejected: "Marked wrong" }[r.human]), el("td", {}, b))); }
  box.replaceChildren(el("div", { className: "scroll", style: "margin-top:22px" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Task", "Result", "Check by a person", "Open"].map(h => el("th", { scope: "col" }, h)))), body)));
}

/* ---- AI model ---- */
const provider = () => document.querySelector("[name=provider]:checked").value;
function fields() { for (const d of document.querySelectorAll("[data-for]")) d.hidden = !d.dataset.for.split(" ").includes(provider()); $("m-msg").textContent = ""; if (provider() === "gemini" && !$("m-name").value) $("m-name").value = "gemini-3.8-flash"; }
function nowModel() { const b = $("model-now"); b.replaceChildren(); if (!setup.model) return; const x = el("button", { type: "button" }, "Disconnect"); x.onclick = async () => { await api("/api/model", null, "DELETE"); setup.model = null; nowModel(); drawAgents(); say("Disconnected"); };
  b.append(el("div", {}, el("p", {}, `Connected to ${setup.model.model}${setup.model.local ? " on this computer" : ""}`), x)); }
async function showModel() {
  fields(); nowModel(); let list = []; try { list = (await api("/api/models")).ollama; } catch { /* shown below */ }
  const s = $("m-ollama"); s.replaceChildren(...list.map(m => el("option", { value: m }, m))); s.disabled = !list.length;
  $("ollama-help").textContent = list.length ? "Larger models make better decisions but take longer." : "No models found. Start Ollama, download a model that suits your computer, then open this page again.";
}
for (const r of document.querySelectorAll("[name=provider]")) r.onchange = fields;
$("model-form").onsubmit = async ev => {
  ev.preventDefault(); const p = provider(), msg = $("m-msg"); msg.textContent = ""; const model = p === "ollama" ? $("m-ollama").value : $("m-name").value.trim();
  if (!model) { msg.textContent = p === "ollama" ? "Ollama has no model to use yet." : "Enter the model name."; return; }
  $("m-go").disabled = true; $("m-go").textContent = "Testing the connection";
  try { const r = await api("/api/model", { provider: p, model, url: $("m-url").value.trim(), key: p === "ollama" ? "" : $("m-key").value }); setup.model = r.current; $("m-key").value = ""; drawAgents(); $("agent").value = $("bench-agent").value = "ai"; nowModel(); say(`Connected. The model answered in ${r.seconds} seconds.`); $("model-now").firstChild.firstChild.textContent += `. It answered in ${r.seconds} seconds.`; scrollTo(0, 0); }
  catch (x) { msg.textContent = x.message; } finally { $("m-go").disabled = false; $("m-go").textContent = "Connect and test"; }
};

/* ---- pages ---- */
function route() {
  let v = location.hash.slice(1); if (!["run", "benchmark", "results", "model"].includes(v) || (REC && ["results", "model"].includes(v))) v = "run";
  for (const s of document.querySelectorAll("main>section")) s.hidden = s.id !== `view-${v}`;
  for (const a of document.querySelectorAll(".top nav a")) a.hash === `#${v}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  if (v === "benchmark" && !benchJobRunning()) showBench(); if (v === "results") showHistory(); if (v === "model") showModel();
}
const benchJobRunning = () => !$("bench-stop").hidden;
addEventListener("hashchange", () => { route(); scrollTo(0, 0); });

(async () => {
  sound(); $("stage").classList.add("idle");
  if (REC) { setup.tasks = REC.tasks; bench = REC.benchmark; $("recorded").hidden = false; for (const e of document.querySelectorAll("[data-live]")) e.hidden = true;
    for (const r of document.querySelectorAll("[name=profile]")) r.disabled = !REC.runs.some(x => x.profile === r.value); const p = document.querySelector("[name=profile]:not(:disabled)"); if (p) p.checked = true; $("go").textContent = "Play test"; $("agent").disabled = true;
    if (REC.runs.length === 1) $("agent").replaceChildren(el("option", {}, REC.runs[0].record.case.environment.agent)); if (!bench.rule) document.querySelector('.top nav a[href="#benchmark"]').hidden = true; }
  else { try { Object.assign(setup, await api("/api/setup")); bench = await api("/api/benchmark"); } catch (x) { halt("Blackout isn't running", x.message); return; } drawAgents(); }
  drawTasks(); route();
})();
})();
