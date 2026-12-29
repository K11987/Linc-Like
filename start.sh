#!/usr/bin/env bash
# ShotCraft launcher (macOS / Linux)
# 用法： ./start.sh [工程目录] [端口]
# 首次运行会自动补依赖（FFmpeg），之后完全离线。
set -e
ROOT="${1:-.}"
PORT="${2:-8765}"
HERE="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$HERE"
export PYTHONIOENCODING=utf-8

PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$c" >/dev/null 2>&1; then
    if "$c" -c "import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" 2>/dev/null; then PY="$c"; break; fi
  fi
done

if [ -z "$PY" ]; then
  echo ""
  echo "  没有找到 Python 3.10+，ShotCraft 装不了 Python，需要你先装一次。"
  echo ""
  case "$(uname -s)" in
    Darwin) echo "      brew install python@3.12" ;;
    *)      echo "      sudo apt install python3        # Debian/Ubuntu"
            echo "      sudo dnf install python3        # Fedora/RHEL" ;;
  esac
  echo ""
  exit 1
fi

echo "检查运行环境..."
"$PY" -m shotcraft doctor || {
  echo ""
  echo "  上面写着缺什么、怎么装。装完重跑本脚本就行。"
  exit 1
}

if [ ! -f "$ROOT/project.json" ]; then
  echo ""
  echo "  $ROOT 下面还没有工程文件。先建一个："
  echo "      $PY -m shotcraft new /path/to/clip.mp4 --root $ROOT"
  echo ""
fi

URL="http://127.0.0.1:$PORT/"
( sleep 2; (command -v open >/dev/null 2>&1 && open "$URL") || (command -v xdg-open >/dev/null 2>&1 && xdg-open "$URL") ) >/dev/null 2>&1 &

echo ""
echo "  ShotCraft 已启动 -> $URL"
echo "  Ctrl+C 停止。"
echo ""
exec "$PY" -m shotcraft serve --root "$ROOT" --port "$PORT"
