#!/bin/bash
# One run of the team harness on Claude Code, with the benchmark unchanged.
#   cd <WeightBench folder>; CLAUDE_BIN=<claude 2.1.358> TOKEN_FILE=<file> bash <this repo>/agents/team/run_team_claude.sh TASK SAMPLE
# TOKEN_FILE holds the token of `claude setup-token`. It is read when the run starts and passed on through a pipe and the environment;
# it is never printed and never written to another file. Every run gets a clean home. This script is not part of the harness fingerprint.
set -euo pipefail
[ $# -eq 2 ] || { sed -n 2,5p "$0"; exit 2; }
TASK=$1 SAMPLE=$2 HERE=$(cd "$(dirname "$0")" && pwd) M=claude-haiku-5-5
[ -d weightbench ] && [ -x "${WB_HARNESS_VENV:-}/bin/python" ] || { echo "start this in the WeightBench folder, with WB_HARNESS_VENV and WB_AGENT_VENV set (skill/SKILL.md, step 4)"; exit 2; }
[ -x "${CLAUDE_BIN:-}" ] && [ -s "${TOKEN_FILE:-}" ] || { echo "set CLAUDE_BIN (the claude program) and TOKEN_FILE"; exit 2; }
RUN=runs/${TASK}__cmd-${M}__s0__r$SAMPLE; [ ! -e "$RUN" ] || { echo "$RUN exists. A run id is used once: take the next free sample number"; exit 2; }
H=$(mktemp -d /var/tmp/wb-home-XXXXXX)   # outside your own home folder: the benchmark's log keeps this path and is public
mkdir -p "$H/.local/bin" "$H/.claude" "$H/.config/claude" "$H/.wbteam/configs" "$H/.wbteam/prompts"; echo '{}' > "$H/.claude.json"
cp "$CLAUDE_BIN" "$H/.local/bin/claude"
cp "$HERE"/{team_agent,claude_model,loop_agent,events}.py "$HERE/run_team.sh" "$H/.wbteam/"; cp "$HERE"/prompts/*.md "$H/.wbteam/prompts/"; cp "$HERE/configs/$M.json" "$H/.wbteam/configs/"
E=(HOME="$H" PATH="$WB_HARNESS_VENV/bin:$H/.local/bin:/usr/bin:/bin" LANG=C.UTF-8 USER=wb TMPDIR="${TMPDIR:-/tmp}" OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}" WB_HARNESS_VENV="$WB_HARNESS_VENV" WB_AGENT_VENV="${WB_AGENT_VENV:-}" PYTHONPATH="$PWD")
[ -d "artifacts/$TASK" ] || env -i "${E[@]}" "$WB_HARNESS_VENV/bin/python" -m weightbench build --task "$TASK" --seed 0
exec 3< <(tr -d '\n' < "$TOKEN_FILE")
exec env -i "${E[@]}" bash -c 'export CLAUDE_CODE_OAUTH_TOKEN="$(cat <&3)"; exec 3<&-; exec "$@"' wb "$WB_HARNESS_VENV/bin/python" -m weightbench run --task "$TASK" --sample "$SAMPLE" --model "$M" --condition full --max-turns 200 \
  --agent cmd --python-agent --agent-home .wbteam,.claude,.claude.json,.config/claude,.local/bin --allow-host api.anthropic.com --agent-transcript-format claude-stream-json \
  --agent-cmd "python $H/.wbteam/team_agent.py --config $H/.wbteam/configs/$M.json --prompt-file {prompt_file} --max-turns {max_turns} --seed $SAMPLE"
