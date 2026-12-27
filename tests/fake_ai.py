"""A stand-in for an AI service, so the whole path is tested over real HTTP without a key.

It makes simple decisions from the announcements alone. It is NOT evidence of how a real model performs.
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def decide(u: dict) -> dict:
    now, goal, used = u["now"].lower(), u["goal"].lower(), " ".join(u["recent"]).lower()
    move = "next_item" if "next_item" in u["_system"] else "tab"
    if m := re.search(r"application number (\d+)", now):
        return {"kind": "done", "text": m[1], "reason": "I heard the application number."}
    if "send application, button" in now or "submit, button" in now or "start application, button" in now or ("continue, button" in now and "type:" in used):
        return {"kind": "activate_item" if move == "next_item" else "enter", "reason": "This button does what the goal asks."}
    if "sent" in used:
        return {"kind": "done", "reason": "Done."}
    if "textbox" in now and "no name" not in now:
        for v in u["values_to_type"]:
            if v.lower() not in used and v.lower() not in now and ("roll" in now) == v.startswith("MH"):
                return {"kind": "type", "text": v, "reason": "This field matches a detail in the goal."}
    if u["times_heard"] >= 3:
        return {"kind": "give_up", "reason": "Everything is repeating and nothing matches the goal."}
    return {"kind": move, "reason": "This isn't what I need yet."}


def start(status: int = 200):
    class H(BaseHTTPRequestHandler):
        seen: list = []

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            H.seen.append((dict(self.headers), body))
            u = json.loads(body["messages"][1]["content"]) | {"_system": body["messages"][0]["content"]}
            out = json.dumps({"choices": [{"message": {"content": json.dumps(decide(u))}}], "usage": {"total_tokens": 400}}).encode()
            self.send_response(status)
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/v1/chat/completions", H.seen
