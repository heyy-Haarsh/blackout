"""Deterministic facts about the controls a task needs. No AI in this file."""
from __future__ import annotations
import html as _html
import json
import re
from pathlib import Path
from .browser import Blocked, Browser, _val
from .models import Finding, Task

AXE = Path(__file__).parent.parent / "vendor" / "axe.min.js"


def control_run(pw_browser, task: Task) -> tuple[bool, str]:
    """Same task with a mouse and full page access. If this fails, the task proves nothing."""
    b, at = None, 0
    try:
        b = Browser(pw_browser, task.url, external=task.external)
        for at, s in enumerate(task.steps, 1):
            if s.do == "activate":
                b.page.click(s.selector, timeout=2000)
            elif s.do == "type":
                b.page.fill(s.selector, s.value, timeout=2000)
            else:
                b.page.get_by_text(s.label).first.wait_for(state="visible", timeout=2000)
            b.guard()
        b.page.wait_for_timeout(60)
        ok = bool(b.page.evaluate(task.success_js))
        return ok, "Works with a mouse." if ok else "The task cannot be finished even with a mouse, so it says nothing about accessibility."
    except Blocked as e:
        return False, str(e)
    except Exception as e:
        if "net::" in str(e) or b is None:
            return False, "The page could not be opened."
        if task.external:   # on someone's own page, a wrong selector is as likely as a broken page
            return False, f"Step {at} (“{task.steps[at - 1].label}”) could not be done with a mouse. Check its place on the page, then try again."
        return False, "The task cannot be finished even with a mouse, so it says nothing about accessibility."
    finally:
        if b:
            b.close()


def _ax(b: Browser, sel: str) -> dict:
    o = b.cdp.send("Runtime.evaluate", {"expression": f"document.querySelector({json.dumps(sel)})"})["result"]
    return b.cdp.send("Accessibility.getPartialAXTree", {"objectId": o["objectId"], "fetchRelatives": False})["nodes"][0]


def _tab_reaches(b: Browser, sel: str, limit: int = 60) -> tuple[bool, bool]:
    """Returns (reached, trapped). Trapped: Tab, Shift+Tab and Escape all fail to leave a small set."""
    count = b.page.evaluate("[...document.querySelectorAll('a[href],button,input,select,textarea,[tabindex]')]"
                            ".filter(e => !e.disabled && e.tabIndex >= 0 && e.getClientRects().length).length")
    is_target = f"document.activeElement === document.querySelector({json.dumps(sel)})"
    seen: list[int] = []
    for _ in range(min(limit, 2 * count + 3)):
        b.page.keyboard.press("Tab")
        if b.page.evaluate(is_target):
            return True, False
        seen.append(b._focused()[0])
    stuck = set(seen[-count:]) if count else set()
    if not stuck or 0 in stuck or len(stuck) >= count:
        return False, False
    for key in ("Escape", "Shift+Tab", "Shift+Tab", "Shift+Tab"):
        b.page.keyboard.press(key)
        if b._focused()[0] not in stuck:
            return False, False
    return False, True


def _advise(f: Finding, raw: str, label: str) -> Finding:
    """Suggested markup is built from templates, never written by a model."""
    raw = re.sub(r"<svg.*?</svg>", "<svg>...</svg>", raw, flags=re.S)
    raw = re.sub(r'\s(on\w+|style)="[^"]*"', "", raw)   # shown without event code, which only adds noise
    f.html, q = raw[:400], _html.escape(label, quote=True)
    add = lambda attr: re.sub(r"^<([\w-]+)", lambda m: f"<{m[1]} {attr}", f.html, count=1)
    if f.kind == "unnamed_control":
        f.fix_code, f.fix_note = add(f'aria-label="{q}"'), "Visible text inside the control is even better than a hidden name."
    elif f.kind == "unlabelled_field":
        i = re.search(r'\bid="([^"]+)"', f.html)
        f.fix_code = f'<label for="{i[1]}">{q}</label>\n{f.html}' if i else add(f'aria-label="{q}"')
        f.fix_note = "Connect the visible label to the field, so clicking the label also works."
    elif f.kind == "keyboard_unreachable":
        f.fix_code, f.fix_note = f'<button type="button">{q}</button>', "Use a real button. It works with a mouse, a keyboard and a screen reader."
    elif f.kind == "keyboard_trap":
        f.fix_note = "Don't block the Tab key. If this is a dialog, let people close it with Escape and return focus to where they were."
    else:
        f.fix_code, f.fix_note = add('role="status"'), "Keep this container on the page before the text changes, so the change is announced."
    return f


def inspect(pw_browser, task: Task) -> list[Finding]:
    """Walk the task with the mouse, and test each needed control just before using it."""
    b, out = Browser(pw_browser, task.url, external=task.external), []
    try:
        for i, s in enumerate(task.steps):
            if s.do == "hear":
                continue
            node = _ax(b, s.selector)
            name, field = _val(node, "name"), s.do == "type"
            if not name:
                kind = "unlabelled_field" if field else "unnamed_control"
                out.append(Finding(kind=kind, step=i, fact=f"The {_val(node, 'role') or 'control'} has no accessible name.",
                                   repair=f"Added the name “{s.label}”."))
            reached, trapped = _tab_reaches(b, s.selector)
            if trapped:
                out.append(Finding(kind="keyboard_trap", step=i,
                                   fact="Focus cycles inside part of the page. Tab, Shift+Tab and Escape do not leave it.",
                                   repair="Stopped the page from blocking the Tab key."))
            elif not reached:
                out.append(Finding(kind="keyboard_unreachable", step=i,
                                   fact="Pressing Tab through the whole page never reaches this control.",
                                   repair="Made it work with the keyboard."))
            b.page.evaluate("window.__bo_live = []")
            if field:
                b.page.fill(s.selector, s.value)
            else:
                b.page.click(s.selector)
            b.page.wait_for_timeout(80)
            b.guard()
            nxt = task.steps[i + 1] if i + 1 < len(task.steps) else None
            if nxt and nxt.do == "hear" and nxt.selector:
                live = b.page.evaluate("window.__bo_live")
                focus = b.observe()
                heard = any(nxt.label.casefold() in t.casefold() for t in [*live, focus.name])
                if not heard and b.page.get_by_text(nxt.label).first.is_visible():
                    out.append(Finding(kind="silent_update", step=i + 1,
                                       fact="New text appears on screen without a live announcement or focus change.",
                                       repair="Made the new text announce itself."))
        for f in out:
            s = task.steps[f.step]
            raw = b.page.evaluate("s => { const e = document.querySelector(s); return e ? e.cloneNode(true).outerHTML : ''; }", s.selector)
            _advise(f, raw, s.label)
    finally:
        b.close()
    return out


def axe_rules(pw_browser, task: Task) -> list[str]:
    """Independent second opinion on the first page state. Rule ids only."""
    b = Browser(pw_browser, task.url, external=task.external)
    try:
        b.page.evaluate(AXE.read_text(encoding="utf-8"))
        return b.page.evaluate("axe.run().then(r => r.violations.map(v => v.id))")
    finally:
        b.close()


def repair_js(task: Task, f: Finding) -> str:
    """Temporary change in our own browser tab. Nothing is sent to the website."""
    s = task.steps[f.step]
    q = f"document.querySelector({json.dumps(s.selector)})"
    if f.kind in ("unnamed_control", "unlabelled_field"):
        return f"{q}.setAttribute('aria-label', {json.dumps(s.label)})"
    if f.kind == "keyboard_unreachable":
        return (f"(() => {{ const e = {q}; e.tabIndex = 0; if (!e.hasAttribute('role') && !/^(A|BUTTON|INPUT)$/.test(e.tagName))"
                " e.setAttribute('role','button'); e.addEventListener('keydown', v => { if (v.key==='Enter'||v.key===' ')"
                " { v.preventDefault(); e.click(); } }); })()")
    if f.kind == "keyboard_trap":
        return "window.addEventListener('keydown', e => { if (e.key==='Tab') e.stopImmediatePropagation(); }, true)"
    return f"{q}.setAttribute('role','status')"
