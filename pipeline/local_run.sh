#!/bin/bash
# local_run.sh HUB PR SHA: the three jobs of verify.yml on this machine, against the local stand-in hub. ALLOW_FAKE=yes for test data.
set -u; cd "$(dirname "$0")/.."; HUB=$1 PR=$2 SHA=$3; W="${WORK:?}/pr-$PR-${SHA:0:10}"; mkdir -p "$W/in" "$W/out"
PY="${PYTHON:?}"; F=(); [ "${ALLOW_FAKE:-}" = yes ] && F=(--allow-fake)
A=$("$PY" -B -c "import sys;sys.path.insert(0,'.');from wbc.hub import make_hub;print(next(p['author'] for p in make_hub('$HUB').list_prs('inbox') if p['num']==$PR))") || exit 1
"$PY" -B -m pipeline.fetch --hub "$HUB" --pr "$PR" --sha "$SHA" --out "$W/in" || { echo "fetch exit $?"; exit 3; }
PYTHON="$PY" pipeline/sandbox.sh --in "$W/in" --bench "${BENCH:?}" --artifacts "${ARTIFACTS:?}" --out "$W/out" --pr "$PR" --sha "$SHA" --author "$A" "${F[@]}" > "$W/verify.log" 2>&1; echo "verify exit $?"
"$PY" -B -m pipeline.prepublish --hub "$HUB" --report "$W/out/report.json"; echo "prepublish exit $?"
