#!/usr/bin/env python3
"""relay.py: passes model calls from the sandbox to one provider and adds the key, so the contestant never sees it.
    RELAY_KEY=... relay.py --port 8124 --url https://api.example.com/v1/chat/completions --config configs/x.json --cap-usd 8 --spend spend.jsonl
Loopback only, one model only, one address only. When the spending cap is reached it answers 402 and the run ends as `usage_limit`; it still counts.
Set --cap-usd to the sum you may spend: it also stops a run that is under way."""
import argparse, http.server, json, os, threading, time, urllib.error, urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True); ap.add_argument("--url", required=True); ap.add_argument("--config", type=Path, required=True)
ap.add_argument("--cap-usd", type=float, required=True); ap.add_argument("--spend", type=Path, required=True)
a = ap.parse_args(); c = json.loads(a.config.read_text()); KEY, lock = os.environ.pop("RELAY_KEY"), threading.Lock()
spent = sum(json.loads(x)["usd"] for x in a.spend.read_text().splitlines()) if a.spend.exists() else 0.0


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass

    def answer(self, code, data):
        self.send_response(code); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_POST(self):
        global spent
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            ok = json.loads(body)["model"] == c["model"]
        except (ValueError, KeyError, TypeError):
            ok = False
        if self.path != "/v1/chat/completions" or not ok:
            return self.answer(403, b"{}")
        if spent >= a.cap_usd:
            return self.answer(402, b'{"error":"spending cap reached"}')
        try:
            data = urllib.request.urlopen(urllib.request.Request(a.url, body, {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}), timeout=280).read(); code = 200
        except urllib.error.HTTPError as e:
            return self.answer(e.code, e.read()[:2000].replace(KEY.encode(), b"***"))
        except OSError:
            return self.answer(502, b"{}")
        u = json.loads(data).get("usage") or {}; p = c["usd_per_million"]
        usd = (u.get("prompt_tokens", 0) * p["input"] + u.get("completion_tokens", 0) * p["output"]) / 1e6
        with lock:
            spent += usd
            with a.spend.open("a") as f:
                f.write(json.dumps({"at": int(time.time()), "in": u.get("prompt_tokens"), "out": u.get("completion_tokens"), "usd": round(usd, 6)}) + "\n")
        self.answer(code, data)


print(f"relay on 127.0.0.1:{a.port}, {c['model']}, spent {spent:.3f} of {a.cap_usd} USD", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
