#!/usr/bin/env bash
# Run the intake verifier (pipeline/verify.py, or SANDBOX_SCRIPT) inside bubblewrap.
#
#   pipeline/sandbox.sh --in DIR --bench DIR --artifacts DIR --out DIR --pr N --sha S --author U [--allow-fake]
#
# Inside the sandbox: no network (own network namespace, loopback only), empty environment, no $HOME, an
# empty /tmp of its own, every input read-only, only --out writable (the report goes to OUT/report.json, scratch to OUT/work),
# a wall-clock limit, an address-space limit and a process limit. The contributor's files are data: nothing in
# them is executed here; only the verifier and the benchmark's grader run.
#
# Environment (all optional):
#   PYTHON             interpreter on the host (default: python3). Its prefix folders are bound read-only.
#   SANDBOX_TIMEOUT    seconds (default 900)
#   SANDBOX_MEM_MB     address-space limit in MiB (default 8192; torch reserves much virtual memory)
#   SANDBOX_NPROC      extra processes allowed on top of the current count of this user (default 1024; jax, needed by TR02-CTRL-001, starts many)
#   SANDBOX_SCRIPT     script to run instead of pipeline/verify.py (tests use this)
set -euo pipefail

usage() { echo "usage: $0 --in DIR --bench DIR --artifacts DIR --out DIR [verify.py options]" >&2; exit 2; }

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
PYTHON="${PYTHON:-python3}"
TIMEOUT="${SANDBOX_TIMEOUT:-900}"
MEM_MB="${SANDBOX_MEM_MB:-8192}"
NPROC_EXTRA="${SANDBOX_NPROC:-1024}"
SCRIPT="${SANDBOX_SCRIPT:-$repo/pipeline/verify.py}"

in_dir=""; bench_dir=""; art_dir=""; out_dir=""
passthrough=()
while [ $# -gt 0 ]; do
  case "$1" in
    --in) in_dir="$2"; shift 2 ;;
    --bench) bench_dir="$2"; shift 2 ;;
    --artifacts) art_dir="$2"; shift 2 ;;
    --out) out_dir="$2"; shift 2 ;;
    --) shift ;;
    *) passthrough+=("$1"); shift ;;
  esac
done
[ -n "$in_dir" ] && [ -n "$bench_dir" ] && [ -n "$art_dir" ] && [ -n "$out_dir" ] || usage
for d in "$in_dir" "$bench_dir" "$art_dir" "$out_dir"; do
  [ -d "$d" ] || { echo "not a folder: $d" >&2; exit 2; }
done

command -v bwrap >/dev/null 2>&1 || { echo "bwrap is not installed" >&2; exit 2; }
py="$(command -v "$PYTHON")" || { echo "python not found: $PYTHON" >&2; exit 2; }
# keep the venv path (not the resolved one): a venv is recognised by its pyvenv.cfg next to bin/python
py_real="$(readlink -f "$py")"

abs() { (cd "$1" && pwd -P); }
in_dir="$(abs "$in_dir")"; bench_dir="$(abs "$bench_dir")"; art_dir="$(abs "$art_dir")"
out_dir="$(abs "$out_dir")"; repo="$(abs "$repo")"
script_dir="$(abs "$(dirname "$SCRIPT")")"
script="$script_dir/$(basename "$SCRIPT")"

# Folders the interpreter lives in (a venv points at a base install somewhere else): bound read-only.
prefixes="$("$py" -I -B -c 'import sys; print(sys.prefix); print(sys.base_prefix); print(sys.base_exec_prefix)')"
prefixes="$prefixes"$'
'"$(dirname "$(dirname "$py_real")")"

args=(
  --unshare-all --die-with-parent --new-session
  --clearenv
  --setenv PATH /usr/bin:/bin
  --setenv LANG C.UTF-8
  --setenv HOME /nonexistent
  --setenv PYTHONDONTWRITEBYTECODE 1
  --setenv OMP_NUM_THREADS 1
  --setenv OPENBLAS_NUM_THREADS 1
  --setenv MKL_NUM_THREADS 1
  --proc /proc
  --dev /dev
  --tmpfs /tmp
  --setenv TMPDIR /tmp
  --ro-bind /usr /usr
  --ro-bind-try /etc /etc
)
for link in bin sbin lib lib64; do
  if [ -L "/$link" ]; then args+=(--symlink "$(readlink "/$link")" "/$link")
  elif [ -d "/$link" ]; then args+=(--ro-bind "/$link" "/$link"); fi
done
declare -A seen=()
while IFS= read -r p; do
  [ -n "$p" ] || continue
  case "$p" in /usr|/usr/*) continue ;; esac
  if [ -z "${seen[$p]:-}" ]; then seen[$p]=1; args+=(--ro-bind "$p" "$p"); fi
done <<<"$prefixes"
# Read-only: our code folders; the benchmark checkout, every top-level entry except runs/ (the benchmark's own
# runs are private and the verifier has no use for them; git status needs the whole tracked tree and .git); the
# artifacts; the submission; the script's folder.
ro_paths=("$repo/pipeline" "$repo/wbc" "$repo/schemas" "$repo/agents")
for entry in "$bench_dir"/* "$bench_dir"/.[!.]*; do
  [ -e "$entry" ] || continue
  [ "$(basename "$entry")" = "runs" ] && continue
  ro_paths+=("$entry")
done
ro_paths+=("$art_dir" "$in_dir" "$script_dir")
for d in "${ro_paths[@]}"; do
  [ -e "$d" ] || continue
  if [ -z "${seen[$d]:-}" ]; then seen[$d]=1; args+=(--ro-bind "$d" "$d"); fi
done
args+=(--bind "$out_dir" "$out_dir" --chdir "$out_dir")

mkdir -p "$out_dir/work"
# verifier arguments: the report and the scratch folder live in OUT, the inputs are the read-only folders above
verify_args=(--in "$in_dir" --out "$out_dir/report.json" --bench "$bench_dir" --artifacts "$art_dir"
             --work "$out_dir/work" "${passthrough[@]}")

# process limit: RLIMIT_NPROC counts every thread of this user (not only processes), so it is set above the current
# thread count; the sandboxed program may start SANDBOX_NPROC more threads or processes, no more
current="$(ps -L -u "$(id -u)" --no-headers 2>/dev/null | wc -l)"
nproc=$(( current + NPROC_EXTRA ))
as_bytes=$(( MEM_MB * 1024 * 1024 ))

set +e
timeout --kill-after=15 "$TIMEOUT" \
  prlimit --as="$as_bytes" --nproc="$nproc" -- \
  bwrap "${args[@]}" -- "$py" -I -B "$script" "${verify_args[@]}"
rc=$?
set -e
exit "$rc"
