#!/usr/bin/env bash
# ShotCraft launcher (macOS / Linux)
# usage: ./start.sh [project-dir] [port]
set -e
ROOT="${1:-.}"
PORT="${2:-8765}"
HERE="$(cd "$(dirname "$0")" && pwd)"

command -v python3 >/dev/null || { echo "python3 not found"; exit 1; }
command -v ffmpeg >/dev/null || echo "warning: ffmpeg not in PATH (set SHOTCRAFT_FFMPEG)"

export PYTHONPATH="$HERE"
export PYTHONIOENCODING=utf-8

[ -f "$ROOT/project.json" ] || echo "warning: no project.json in $ROOT"

( sleep 2; (command -v open >/dev/null && open "http://127.0.0.1:$PORT/") || (command -v xdg-open >/dev/null && xdg-open "http://127.0.0.1:$PORT/") ) &

echo "ShotCraft -> http://127.0.0.1:$PORT/"
exec python3 -m shotcraft serve --root "$ROOT" --port "$PORT"
