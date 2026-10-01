#!/bin/bash
# One-shot setup: venv, deps, and the twice-daily launchd job.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# Needs 3.11+; prefer an explicit $PYTHON, else the newest one on PATH.
PYTHON="${PYTHON:-$(command -v python3.13 || command -v python3.12 || command -v python3.11 || echo python3)}"
# Resolve symlinks (e.g. uv's ~/.local/bin shims): a venv built through a shim
# can't find its standard library.
PYTHON="$("$PYTHON" -c 'import os, sys; print(os.path.realpath(sys.executable))')"
echo "==> creating virtualenv with $PYTHON"
"$PYTHON" -m venv --clear .venv
./.venv/bin/pip -q install -r requirements.txt

[ -f config.yaml ] || { cp config.example.yaml config.yaml; echo "==> created config.yaml — edit it"; }

echo "==> installing schedules"
mkdir -p ~/Library/LaunchAgents
for job in com.jobcrawler.twicedaily; do
  sed "s|__DIR__|$DIR|g" "$job.plist" > ~/Library/LaunchAgents/"$job.plist"
  launchctl unload ~/Library/LaunchAgents/"$job.plist" 2>/dev/null || true
  launchctl load  ~/Library/LaunchAgents/"$job.plist"
  echo "    $job"
done
echo "    scan + email of jobs posted in the last 24h, daily at 09:00 and 21:00"

cat <<'MSG'

Done. Three things left, all yours to do:
  1. Put your resume in this folder and point resume_path at it in config.yaml
  2. Edit run.sh and paste in your secrets (LLM key if used + Gmail App Password)
  3. Verify email works:   ./run.sh test

MSG
