#!/usr/bin/env bash
# ShotCraft launcher (macOS / Linux)
# 用法： ./start.sh [工程目录] [端口]
#
# 缺东西时会停下来问一句，按 Y 才动手，回车什么都不做。
# 装的东西只落在本项目内，不写系统目录、不改 PATH。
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
  echo "  这台机器上没有 Python 3.10+。ShotCraft 跑在 Python 上，没有它起不来。"
  echo "  （程序没法给自己装 Python，这一步只能你来。）"
  echo ""
  case "$(uname -s)" in
    Darwin)
      if command -v brew >/dev/null 2>&1; then
        printf "  要我用 Homebrew 帮你装 Python 吗？[y/N] "
        read -r ans
        case "$ans" in
          y|Y|yes|是) brew install python@3.12; echo ""; echo "  装好了，重跑 ./start.sh"; exit 0 ;;
        esac
        echo "  那手动装：brew install python@3.12"
      else
        echo "  先装 Homebrew：https://brew.sh   然后 brew install python@3.12"
      fi ;;
    *)
      echo "  手动装，一条命令："
      echo "      sudo apt install python3        # Debian / Ubuntu"
      echo "      sudo dnf install python3        # Fedora / RHEL"
      echo "      sudo pacman -S python           # Arch"
      echo "  （要 sudo 密码，所以这一步不替你跑。）" ;;
  esac
  echo ""
  exit 1
fi

echo "检查运行环境..."
# 少了 FFmpeg 会在这里问一句，回车＝不装
"$PY" -m shotcraft doctor --install || {
  echo ""
  echo "  还差依赖，装完再跑本脚本。"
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
