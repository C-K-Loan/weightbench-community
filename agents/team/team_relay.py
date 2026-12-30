#!/usr/bin/env python3
"""relay for team-agent: loopback only, one model, key added here. Before every call it sets aside the most that call can cost
(every byte of the request as one token, plus max_tokens of output) and answers 402 if that could pass the cap. A call without a clear answer is booked at that full amount."""
import argparse, http.server, json, os, threading, time, urllib.error, urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True); ap.add_argument("--url", required=True); ap.add_argument("--config", type=Path, required=True)
ap.add_argument("--cap-usd", type=float, required=True); ap.add_argument("--spend", type=Path, required=True)
a = ap.parse_args(); c = json.loads(a.config.read_text()); KEY, lock, P = os.environ.pop("RELAY_KEY"), threading.Lock(), c["usd_per_million"]
spent = sum(json.loads(x)["usd"] for x in a.spend.read_text().splitlines()) if a.spend.exists() else 0.0
held = 0.0


def book(hold, usd, **facts):
    global spent, held
    with lock:
        held -= hold; spent += usd
        if usd:
            with a.spend.open("a") as f:
                f.write(json.dumps({"at": int(time.time()), "usd": round(usd, 6), **facts}) + "\n")


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass

    def answer(self, code, data):
        self.send_response(code); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_POST(self):
        global held
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            q = json.loads(body); good = q["model"] == c["model"] and 0 < q["max_tokens"] <= c["body"]["max_tokens"] and q.get("n", 1) == 1
        except (ValueError, KeyError, TypeError):
            good = False
        if self.path != "/v1/chat/completions" or not good:
            return self.answer(403, b"{}")
        most = (len(body) * P["input"] + q["max_tokens"] * P["output"]) / 1e6
        with lock:
            full = spent + held + most > a.cap_usd
            held += 0 if full else most
        if full:
            return self.answer(402, b'{"error":"spending cap reached"}')
        try:
            data = urllib.request.urlopen(urllib.request.Request(a.url, body, {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}), timeout=280).read()
            u = json.loads(data)["usage"]; usd = (u["prompt_tokens"] * P["input"] + u["completion_tokens"] * P["output"]) / 1e6
        except urllib.error.HTTPError as e:
            book(most, 0); return self.answer(e.code, e.read()[:2000].replace(KEY.encode(), b"***"))
        except Exception:
            book(most, most, unclear=True); return self.answer(502, b"{}")
        book(most, usd, **{"in": u["prompt_tokens"], "out": u["completion_tokens"]})
        self.answer(200, data)


print(f"relay on 127.0.0.1:{a.port}, {c['model']}, spent {spent:.3f} of {a.cap_usd} USD", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
