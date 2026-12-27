"""Browser layer. Reads Chromium's accessibility tree over the DevTools Protocol.

This is NOT a screen reader. It exposes the information a screen reader is given,
not what a particular screen reader would say.
"""
from __future__ import annotations
from .models import Action, Observation

LIVE_JS = """(() => {
  window.__bo_live = [];
  const region = n => { const e = n.nodeType === 1 ? n : n.parentElement;
    return e && e.closest('[aria-live=polite],[aria-live=assertive],[role=status],[role=alert],[role=log],output'); };
  const start = () => new MutationObserver(ms => { const seen = new Set();
    for (const m of ms) { const r = region(m.target); if (r && !seen.has(r)) { seen.add(r);
      const t = r.textContent.trim(); if (t) window.__bo_live.push(t); } }
  }).observe(document.documentElement, {subtree:true, childList:true, characterData:true});
  document.documentElement ? start() : document.addEventListener('readystatechange', start, {once:true});
})()"""
STATES = ("expanded", "checked", "pressed", "selected", "disabled", "required", "invalid")
KEYS = {"tab": "Tab", "shift_tab": "Shift+Tab", "enter": "Enter", "space": "Space",
        "escape": "Escape", "arrow_down": "ArrowDown", "arrow_up": "ArrowUp"}
GUARD_JS = """() => { if (document.querySelector('input[type=password]')) return 'a login';
  const f=[...document.querySelectorAll('iframe[src],script[src]')].map(e=>e.src).join(' ');
  if (/recaptcha|hcaptcha|challenges\\.cloudflare|turnstile/i.test(f)) return 'a CAPTCHA';
  if (document.querySelector('[autocomplete^="cc-"]')) return 'a payment form'; return ''; }"""
READ_ROLES = {"StaticText", "button", "link", "textbox", "searchbox", "combobox", "checkbox",
              "radio", "heading", "image", "menuitem", "tab", "switch"}


def _val(node: dict, key: str) -> str:
    v = (node.get(key) or {}).get("value")
    return "" if v is None else str(v).strip()


def launch(pw):
    """Playwright's Chromium, or the Edge or Chrome already on the computer if it isn't installed."""
    try:
        return pw.chromium.launch()
    except Exception as first:
        if "Executable doesn't exist" not in str(first):
            raise
        for channel in ("msedge", "chrome"):
            try:
                return pw.chromium.launch(channel=channel)
            except Exception:
                pass
        raise first


class Blocked(RuntimeError):
    """The page needs something Blackout must not do."""


class Browser:
    def __init__(self, pw_browser, url: str, repairs: list[str] | None = None, settle_ms: int = 60,
                 external: bool = False):
        self.external = external
        # Service workers are blocked on real websites, because they could send data without passing the filter below.
        self.ctx = pw_browser.new_context(viewport={"width": 1000, "height": 700}, service_workers="block" if external else "allow")
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(4000)
        self.settle_ms = settle_ms
        self.page.add_init_script(LIVE_JS)
        if external:   # no form posts, saves or live connections to a real website
            self.ctx.route_web_socket("**/*", lambda ws: ws.close())
            self.ctx.route("**/*", lambda r: r.continue_() if r.request.method in ("GET", "HEAD", "OPTIONS") else r.abort())
        self.page.goto(url, wait_until="load", timeout=30000 if external else 20000)
        self.guard()
        for js in repairs or []:
            self.page.evaluate(js)
        self.cdp = self.ctx.new_cdp_session(self.page)
        self.cdp.send("Accessibility.enable")
        self.cdp.send("DOM.enable")
        self.cursor = -1            # reading position (reader profile only)
        self.reading = False

    def guard(self):
        if self.external and (found := self.page.evaluate(GUARD_JS)):
            raise Blocked(f"The page has {found}. Blackout stops here and does not try to get past it.")

    def rect(self) -> list[int] | None:
        """Where the current control is. Goes to the evidence recorder only."""
        node = abs(self.focus_id())
        if not node:
            return None
        try:
            q = self.cdp.send("DOM.getBoxModel", {"backendNodeId": node})["model"]["border"]
            return [round(min(q[0::2])), round(min(q[1::2])), round(max(q[0::2]) - min(q[0::2])), round(max(q[1::2]) - min(q[1::2]))]
        except Exception:
            return None

    def close(self):
        self.ctx.close()

    # ---- observation
    def _focused(self) -> tuple[int, dict | None]:
        r = self.cdp.send("Runtime.evaluate", {"expression": "document.activeElement"})["result"]
        if "objectId" not in r:
            return 0, None
        nodes = self.cdp.send("Accessibility.getPartialAXTree",
                              {"objectId": r["objectId"], "fetchRelatives": False})["nodes"]
        n = nodes[0]
        if n.get("ignored") or _val(n, "role") in ("RootWebArea", "generic", "none", "") and \
                self.page.evaluate("document.activeElement === document.body"):
            return 0, None
        return n.get("backendDOMNodeId", 0), n

    def items(self) -> list[dict]:
        """Page content in accessibility-tree order, for item-by-item reading."""
        nodes = self.cdp.send("Accessibility.getFullAXTree")["nodes"]
        by_id = {n["nodeId"]: n for n in nodes}
        out: list[dict] = []

        def walk(n):
            role = _val(n, "role")
            if not n.get("ignored") and role in READ_ROLES:
                if role != "StaticText" or _val(n, "name"):   # skip blank text
                    out.append(n)
                return
            for c in n.get("childIds", []):
                if c in by_id:
                    walk(by_id[c])
        if nodes:
            walk(nodes[0])
        return out

    def focus_id(self) -> int:
        if self.reading:
            it = self.items()
            return -(it[self.cursor].get("backendDOMNodeId", 0)) if 0 <= self.cursor < len(it) else 0
        return self._focused()[0]

    def observe(self) -> Observation:
        self.page.wait_for_timeout(self.settle_ms)
        if self.reading:
            it = self.items()
            node = it[self.cursor] if 0 <= self.cursor < len(it) else None
        else:
            node = self._focused()[1]
        live = self.page.evaluate("(() => { const x = window.__bo_live || []; window.__bo_live = []; return x; })()")
        obs = Observation(page_title=self.page.title(), live=live)
        if node:
            role = _val(node, "role")
            obs.role = {"StaticText": "text"}.get(role, role)
            obs.name, obs.value = _val(node, "name"), _val(node, "value")
            for p in node.get("properties", []):
                v = str(p["value"].get("value")).lower()
                if p["name"] in STATES and (v not in ("false", "none") or p["name"] in ("expanded", "checked", "pressed")):
                    obs.states[p["name"]] = v
        return obs

    # ---- action
    def act(self, a: Action):
        kb = self.page.keyboard
        if a.kind in KEYS:
            self.reading = False
            kb.press(KEYS[a.kind])
        elif a.kind == "type":
            if self.reading:
                self._on_item("function(){ (this.nodeType===1?this:this.parentElement).focus() }")
                self.reading = False
            kb.press("ControlOrMeta+A")   # replace, as when tabbing into a field
            kb.insert_text(a.text)
        elif a.kind == "next_item":
            self.reading = True
            n = len(self.items())
            self.cursor = (self.cursor + 1) % n if n else -1
        elif a.kind == "activate_item":
            # Screen readers can activate an item without keyboard focus; approximated by a click.
            self._on_item("function(){ (this.nodeType===1?this:this.parentElement).click() }")

    def _on_item(self, fn: str):
        it = self.items()
        if not 0 <= self.cursor < len(it):
            return
        o = self.cdp.send("DOM.resolveNode", {"backendNodeId": it[self.cursor]["backendDOMNodeId"]})["object"]
        self.cdp.send("Runtime.callFunctionOn", {"objectId": o["objectId"], "functionDeclaration": fn, "userGesture": True})
