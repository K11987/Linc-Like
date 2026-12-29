"""ffmpeg 定位与执行封装（全本地，不依赖任何云服务）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

_HINT = "跑 `python -m shotcraft doctor` 会告诉你缺什么、怎么装。"


def _candidates(name: str) -> list[Path]:
    """按搜索顺序列出可能的位置：本项目自带的 .tools/bin > 常见安装目录。"""
    exe = name + (".exe" if os.name == "nt" else "")
    out: list[Path] = []
    base = Path(__file__).resolve().parent.parent / ".tools" / "bin"
    out.append(base / exe)
    if os.name == "nt":
        for root in (os.environ.get("LOCALAPPDATA"), os.environ.get("PROGRAMDATA")):
            if root:
                out.append(Path(root) / "ShotCraft" / "tools" / "bin" / exe)
        out += [Path(r"C:\ffmpeg\bin") / exe, Path(r"C:\Program Files\ffmpeg\bin") / exe]
    else:
        out += [Path("/usr/bin") / name, Path("/usr/local/bin") / name,
                Path("/opt/homebrew/bin") / name, Path("/snap/bin") / name]
    return out


def _resolve(name: str) -> str | None:
    env = os.environ.get("SHOTCRAFT_" + name.upper())
    if env and Path(env).exists():
        return env
    found = shutil.which(name)
    if found:
        return found
    for p in _candidates(name):
        if p.exists():
            return str(p)
    return None


def ffmpeg() -> str:
    p = _resolve("ffmpeg")
    if not p:
        raise RuntimeError("找不到 ffmpeg。" + _HINT)
    return p


def ffprobe() -> str:
    p = _resolve("ffprobe")
    if not p:
        raise RuntimeError("找不到 ffprobe（通常与 ffmpeg 同目录）。" + _HINT)
    return p


def run(args: list[str], timeout: int = 1800, cwd: str | Path | None = None) -> subprocess.CompletedProcess:
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace", cwd=str(cwd) if cwd else None)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 失败（{r.returncode}）：\n{' '.join(args)}\n{r.stderr[-1500:]}")
    return r


def probe(path: str | Path) -> dict:
    r = subprocess.run(
        [ffprobe(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe 读不到 {path}：{r.stderr[-500:]}")
    data = json.loads(r.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    num, _, den = (video.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if num else 30.0
    return {
        "path": str(path),
        "duration": float(data.get("format", {}).get("duration") or 0),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": round(fps, 3),
        "has_audio": bool(audio),
        "audio_channels": int(audio.get("channels") or 0),
        "audio_rate": int(audio.get("sample_rate") or 44100),
        "size": int(data.get("format", {}).get("size") or 0),
    }


def find_font() -> str:
    """跨平台找一个能画中文的粗体。"""
    env = os.environ.get("SHOTCRAFT_FONT")
    if env and Path(env).exists():
        return env
    cands = [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for c in cands:
        if Path(c).exists():
            return c
    raise RuntimeError("找不到中文字体。请用 SHOTCRAFT_FONT 指定一个 .ttf/.ttc 路径。")


def drawtext_escape(text: str) -> str:
    """drawtext 文本转义（百分号、冒号、反斜杠、单引号）。"""
    return (
        text.replace("\\", r"\\\\")
        .replace(":", r"\:")
        .replace("'", r"\\'")
        .replace("%", r"\%")
        .replace(",", r"\,")
    )
