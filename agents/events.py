"""Prints Claude-style JSON events, the format the benchmark's audit and our trace viewer read."""
import json, time


class Log:
    def __init__(self, model, name, harness=None, price=None):
        self.t0, self.n, self.turns, self.use, self.model = time.time(), 0, 0, {"input_tokens": 0, "output_tokens": 0}, model
        self.price = price or {"input": 0, "output": 0}
        self.out({"type": "system", "subtype": "init", "model": model, "tools": ["Bash"], "agent": name, **({"harness": harness} if harness else {})})

    def out(self, e):
        print(json.dumps({**e, "t": round(time.time() - self.t0, 2), "agent_id": "main"}), flush=True)  # t: seconds since the start

    def note(self, subtype, **facts):
        """something the loop did, not the model: a retry, forgotten steps, a server error"""
        self.out({"type": "system", "subtype": subtype, **facts})

    def say(self, text="", command=None, usage=None, thinking="", call=None):
        self.turns += 1
        for k in self.use:
            self.use[k] += int((usage or {}).get(k) or 0)
        c = ([{"type": "thinking", "thinking": thinking}] if thinking else []) + ([{"type": "text", "text": text}] if text else [])
        if command is not None:
            self.n += 1
            c.append({"type": "tool_use", "id": f"t{self.n}", "name": "Bash", "input": {"command": command}})
        self.out({"type": "assistant", "message": {"role": "assistant", "model": self.model, "content": c, "usage": usage or {}}, **({"call": call} if call else {})})

    def result(self, text):
        self.out({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{self.n}", "content": text}]}})

    def end(self, stop="done", text=""):
        """stop: done, idle (three replies without a command), max_turns, model_server, usage_limit, context_full or harness_error"""
        self.out({"type": "result", "subtype": {"done": "success", "idle": "success", "max_turns": "error_max_turns", "context_full": "error_context", "harness_error": "error_harness"}.get(stop, "error_model_server"), "stop_reason": stop, "is_error": False, "num_turns": self.turns, "result": text, "total_cost_usd": round((self.use["input_tokens"] * self.price["input"] + self.use["output_tokens"] * self.price["output"]) / 1e6, 6),
                  "duration_ms": int(1000 * (time.time() - self.t0)), "usage": self.use})
