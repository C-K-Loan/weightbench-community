#!/bin/bash
# One run of the reference harness, with the benchmark unchanged.
#   cd <WeightBench folder>; bash <this repo>/agents/run_task.sh TASK SAMPLE CONFIG PORT
#   e.g.                     bash ../weightbench-community/agents/run_task.sh TR05-DEAD-001 62 mistral-small-2603-high 8124
# MAX_TURNS=100 in front of the command sets another turn limit, only for a budget experiment (axis F). The fixed setup is 200.
# CONFIG = a file name in agents/configs without .json. PORT = where the model (or agents/relay.py) listens on 127.0.0.1.
set -euo pipefail
[ $# -eq 4 ] || { sed -n 2,6p "$0"; exit 2; }
TASK=$1 SAMPLE=$2 CONFIG=$3 PORT=$4 TURNS=${MAX_TURNS:-200}
[[ $TURNS =~ ^[1-9][0-9]*$ ]] || { echo "MAX_TURNS must be a whole number, not $TURNS"; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
[ -d weightbench ] && [ -x "${WB_HARNESS_VENV:-}/bin/python" ] || { echo "start this in the WeightBench folder, with WB_HARNESS_VENV and WB_AGENT_VENV set (skill/SKILL.md, step 4)"; exit 2; }
[ -f "$HERE/configs/$CONFIG.json" ] || { echo "no such config: $CONFIG. There is: $(cd "$HERE/configs" && ls | sed 's/\.json$//' | tr '\n' ' ')"; exit 2; }
PY=$WB_HARNESS_VENV/bin/python
MODEL=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["model"])' "$HERE/configs/$CONFIG.json")
RUN=runs/${TASK}__cmd-${MODEL//\//_}__s0__r$SAMPLE
[ ! -e "$RUN" ] || { echo "$RUN exists. A run id is used once: take the next free sample number"; exit 2; }
"$PY" -c 'import socket,sys; socket.create_connection(("127.0.0.1", int(sys.argv[1])), 5)' "$PORT" 2>/dev/null || { echo "nothing listens on 127.0.0.1:$PORT. Start the model server or agents/relay.py first"; exit 2; }

# a fresh home for every run, holding only what the contestant may read. It is outside your own home folder on purpose:
# the benchmark's log keeps the agent's path, that log is public and may not be edited
RUNHOME=$(mktemp -d /var/tmp/wb-home-XXXXXX)
mkdir -p "$RUNHOME/.wbloop/configs" "$RUNHOME/.wbloop/prompts"
cp "$HERE/loop_agent.py" "$HERE/events.py" "$HERE/run_task.sh" "$RUNHOME/.wbloop/"   # this script too: it is part of the fingerprint
cp "$HERE/prompts/system.md" "$RUNHOME/.wbloop/prompts/"
cp "$HERE/configs/$CONFIG.json" "$RUNHOME/.wbloop/configs/"

wb() { env -i HOME="$RUNHOME" PATH="$WB_HARNESS_VENV/bin:/usr/bin:/bin" LANG=C.UTF-8 USER=wb TMPDIR="${TMPDIR:-/tmp}" PYTHONPATH="$PWD" \
  OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}" WB_HARNESS_VENV="$WB_HARNESS_VENV" WB_AGENT_VENV="${WB_AGENT_VENV:-}" "$PY" -m weightbench "$@"; }
[ -d "artifacts/$TASK" ] || wb build --task "$TASK" --seed 0
wb run --task "$TASK" --sample "$SAMPLE" --model "$MODEL" --condition full --max-turns "$TURNS" \
  --agent cmd --python-agent --agent-home .wbloop --allow-port "$PORT" --agent-transcript-format claude-stream-json \
  --agent-cmd "python $RUNHOME/.wbloop/loop_agent.py --config $RUNHOME/.wbloop/configs/$CONFIG.json --prompt-file {prompt_file} --port $PORT --max-turns {max_turns} --seed $SAMPLE"

if ! grep -q '"harness"' "$RUN/transcript.jsonl" 2>/dev/null; then
  echo; echo "THE AGENT DID NOT START. First lines of $RUN/transcript.jsonl:"; head -c 600 "$RUN/transcript.jsonl" || true
  echo; echo "Keep the folder, list it under infra_runs in meta.json, fix the cause, and take the next free sample number."; exit 1
fi
echo "done: $RUN"
