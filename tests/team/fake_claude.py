#!/usr/bin/env python3
"""stands in for the claude command: roles answer from FAKE_ROLES (a json file of lists), the optimizer writes a file per part"""
import json, os, sys
a = sys.argv; box = os.environ["FAKE_BOX"]; f = os.path.join(box, "calls.json"); L = json.load(open(f)) if os.path.exists(f) else []
L.append(a[1:]); json.dump(L, open(f, "w")); u = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4}
plan = json.load(open(os.path.join(box, "plan.json")))
if "--system-prompt" in a:
    role = "rev" if "master reviewer of" in a[a.index("--system-prompt") + 1] else "det"; assert a[a.index("--tools") + 1] == ""
    open(os.path.join(box, f"seen-{len(L)}-{role}"), "w").write(sys.stdin.read())
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": plan[role].pop(0), "usage": u, "total_cost_usd": .01, "num_turns": 1}))
else:
    x = plan["opt"].pop(0); x[1] = min(x[1], int(a[-1]) + 1); p = lambda e: print(json.dumps({**e, "session_id": "S"}))
    p({"type": "system", "subtype": "init"}); p({"type": "assistant", "message": {"id": f"c{len(L)}", "content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "echo step"}}], "usage": u}})
    p({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "step"}]}})
    p({"type": "result", "subtype": x[0], "is_error": x[0] != "success", "num_turns": x[1], "usage": u, "total_cost_usd": .1 * sum("--system-prompt" not in c for c in L), "result": x[2]})
json.dump(plan, open(os.path.join(box, "plan.json"), "w"))
