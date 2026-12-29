"""ffmpeg 定位与执行封装（全本地，不依赖任何云服务）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

_WIN_CANDIDATES = [
    r"C:\ffmpeg\bin\ffmpeg.exe",
    r"D:\AI\rea-video\tools\ffmpeg-9.1-full_build\bin\ffmpeg.exe",
]
_POSIX_CANDIDATES = ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg"]


def _resolve(name: str) -> str | None:
    env = os.environ.get("SHOTCRAFT_" + name.upper())
    if env and Path(env).exists():
        return env
    found = shutil.which(name)
    if found:
        return found
    for cand in (_WIN_CANDIDATES if os.name == "nt" else _POSIX_CANDIDATES):
        p = Path(cand)
        if p.name.lower().startswith(name) and p.exists():
            return str(p)
        sibling = p.with_name(name + p.suffix)
        if sibling.name.lower() == name + ".exe" and sibling.exists():
            return str(sibling)
    return None


def ffmpeg() -> str:
    p = _resolve("ffmpeg")
    if not p:
        raise RuntimeError(
            "找不到 ffmpeg。请安装后把 ffmpeg 加入 PATH，"
            "或设置环境变量 SHOTCRAFT_FFMPEG 指向可执行文件。"
        )
    return p


def ffprobe() -> str:
    p = _resolve("ffprobe")
    if not p:
        raise RuntimeError("找不到 ffprobe（通常与 ffmpeg 同目录）。设置 SHOTCRAFT_FFPROBE 指定路径。")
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
