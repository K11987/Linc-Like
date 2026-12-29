"""环境体检。

只做两件事：查清楚缺什么、告诉用户具体怎么补。
**不下载、不安装、不写任何文件** —— 装什么、装在哪儿由用户自己决定。

之所以不做自动下载：FFmpeg 完整构建 110~200MB，替用户决定往他硬盘里塞这个不合适。
把命令写清楚，比替他下载更有用。
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

MIN_PY = (3, 10)

# 出片链路用到的滤镜。缺任何一个都会在渲染到一半时炸，所以体检阶段就要查出来。
NEEDED_FILTERS = ("loudnorm", "zoompan", "drawtext", "aevalsrc", "atrim", "concat", "amix")


def bin_dir() -> Path:
    """约定位置：放这里就会自动被找到。不创建目录。"""
    env = os.environ.get("SHOTCRAFT_TOOLS")
    base = Path(env) if env else Path(__file__).resolve().parent.parent / ".tools"
    return base / "bin"


def activate() -> str | None:
    """用户把 ffmpeg 丢进约定目录时，接进当前进程，省得配 PATH。"""
    d = bin_dir()
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    probe = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    f = d / exe
    if not f.exists():
        return None
    os.environ.setdefault("SHOTCRAFT_FFMPEG", str(f))
    p = d / probe
    if p.exists():
        os.environ.setdefault("SHOTCRAFT_FFPROBE", str(p))
    os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    return str(f)


def _version(exe: str | Path) -> str | None:
    try:
        r = subprocess.run([str(exe), "-hide_banner", "-version"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=20)
        if r.returncode != 0:
            return None
        first = (r.stdout or "").splitlines()[0]
        for tok in first.split():
            if tok[:2].isdigit() and "." in tok:
                return tok.strip()
        return first[:40] or None
    except Exception:
        return None


def _filters_ok(exe: str) -> tuple[bool, list[str]]:
    try:
        r = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=25)
        text = (r.stdout or "") + (r.stderr or "")
    except Exception:
        return False, list(NEEDED_FILTERS)
    missing = [f for f in NEEDED_FILTERS if f" {f} " not in text]
    return not missing, missing


def _find_font() -> str | None:
    env = os.environ.get("SHOTCRAFT_FONT")
    if env and Path(env).exists():
        return env
    try:
        from . import ffmpeg as ff
        return ff.find_font()
    except Exception:
        return None


def _find_rea() -> str | None:
    env = os.environ.get("SHOTCRAFT_REA_VIDEO")
    if env and Path(env).exists():
        return env
    for cand in (Path.cwd() / "rea-video", Path.home() / "rea-video",
                 Path.cwd().parent / "rea-video"):
        if (cand / "skills").exists() or (cand / "rea_video").exists():
            return str(cand)
    return None


def install_hint() -> str:
    """各平台一条命令，直接抄。"""
    sysname = platform.system()
    if sysname == "Windows":
        return (
            "Windows：winget install Gyan.FFmpeg        （装完重开一个终端窗口）\n"
            "不想用 winget：去 https://www.gyan.dev/ffmpeg/builds/ 下 essentials zip，\n"
            "解压后把 bin\\ffmpeg.exe 和 bin\\ffprobe.exe 两个文件拷到：\n"
            f"  {bin_dir()}"
        )
    if sysname == "Darwin":
        return "macOS：brew install ffmpeg"
    return (
        "Linux：sudo apt install ffmpeg          （Debian / Ubuntu）\n"
        "        sudo dnf install ffmpeg          （Fedora / RHEL）\n"
        "        sudo pacman -S ffmpeg            （Arch）"
    )


def doctor() -> dict:
    """逐项体检。返回 {ready, checks:[{key,label,state,detail,fix}]}。"""
    checks = []

    # 1. Python
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PY
    checks.append({
        "key": "python", "label": "Python", "state": "ok" if ok else "fail",
        "detail": f"{v.major}.{v.minor}.{v.micro}（要求 ≥ {MIN_PY[0]}.{MIN_PY[1]}）",
        "fix": "" if ok else (
            "Windows：winget install -e --id Python.Python.3.12\n"
            "         或去 https://www.python.org/downloads/ 下载，安装时勾上 Add to PATH\n"
            "macOS：brew install python@3.12\n"
            "Linux：sudo apt install python3"
        ),
    })

    # 2. FFmpeg / ffprobe
    from . import ffmpeg as ff
    exe = None
    try:
        exe = ff.ffmpeg()
    except Exception:
        activate()
        try:
            exe = ff.ffmpeg()
        except Exception:
            exe = None

    if exe:
        ver = _version(exe) or "版本未知"
        okf, missing = _filters_ok(exe)
        checks.append({
            "key": "ffmpeg", "label": "FFmpeg", "state": "ok" if okf else "warn",
            "detail": f"{ver} · {exe}" + ("" if okf else f" · 缺滤镜：{', '.join(missing)}"),
            "fix": "" if okf else (
                "这个构建的滤镜不全，出片会在中途失败。换一个完整版：\n" + install_hint()
            ),
        })
    else:
        checks.append({
            "key": "ffmpeg", "label": "FFmpeg", "state": "fail",
            "detail": "没找到，最关键的依赖，没有它出不了片",
            "fix": install_hint(),
        })

    try:
        pr = ff.ffprobe()
        checks.append({"key": "ffprobe", "label": "ffprobe", "state": "ok",
                       "detail": pr, "fix": ""})
    except Exception:
        checks.append({
            "key": "ffprobe", "label": "ffprobe", "state": "fail",
            "detail": "没找到（读视频时长、分辨率要用）",
            "fix": "它和 ffmpeg 在同一次安装里，装完一起就有了。",
        })

    # 3. 中文字体（烧字幕、画花字都要）
    font = _find_font()
    checks.append({
        "key": "font", "label": "中文字体", "state": "ok" if font else "warn",
        "detail": font or "没找到能画中文的字体，字幕会变成方块",
        "fix": "" if font else (
            "Windows 自带微软雅黑，一般不会缺；\n"
            "Linux：sudo apt install fonts-noto-cjk\n"
            "macOS：系统自带 PingFang\n"
            "也可自己指定：SHOTCRAFT_FONT=/path/your.ttf"
        ),
    })

    # 4. 可选后端
    rea = _find_rea()
    checks.append({
        "key": "rea", "label": "rea-video（可选）", "state": "ok" if rea else "info",
        "detail": rea or "没装。不影响出片，只是少了「自动拆镜」，需要手动切镜头",
        "fix": "" if rea else (
            "想要一键拆镜：git clone https://github.com/JuneYaooo/rea-video\n"
            "不装也行：new 工程后手填每镜起止时间，或导入别处拆好的结果"
        ),
    })

    ready = all(c["state"] != "fail" for c in checks)
    return {"ready": ready, "checks": checks, "tools_dir": str(bin_dir())}
