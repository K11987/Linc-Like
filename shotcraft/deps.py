"""环境体检，以及「经你同意之后」帮你把 FFmpeg 装好。

默认行为是只检查、只告诉你怎么装，一行代码都不下载。
只有你明确说「装」（`doctor --install` 里回答 Y）才会下，而且：

* 只下到**本项目的** ``.tools/bin``，不写系统目录、不改 PATH、不动注册表；
* 删掉本项目，它跟着一起没了；
* 下完校验字节数和版本，不合格就报错重来，不会留个半截文件骗你说成功了。

FFmpeg 完整构建一百多兆，替你决定往硬盘里塞不合适，所以这件事必须由你点头。
Python 装不了（进程里没法自己装自己），只能给命令，见 ``python_hint()``。
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

MIN_PY = (3, 10)

# 出片链路用到的滤镜。缺任何一个都会在渲染到一半时炸，所以体检阶段就要查出来。
NEEDED_FILTERS = ("loudnorm", "zoompan", "drawtext", "aevalsrc", "atrim", "concat", "amix")

# 按优先级排的下载源。前两个是完整构建，第三个是国内镜像（版本旧，但通常最快）。
WIN_SOURCES = [
    ("https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip", "zip"),
    ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip", "zip"),
]
WIN_NPM_FALLBACK = [
    ("https://registry.npmmirror.com/@ffmpeg-installer/win32-x64/-/win32-x64-4.1.0.tgz", "tgz"),
    ("https://registry.npmmirror.com/@ffprobe-installer/win32-x64/-/win32-x64-5.1.0.tgz", "tgz"),
]
LINUX_SOURCES = [
    ("https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz", "tarxz"),
]
# 一个能用的 ffmpeg 二进制不可能这么小。专门用来抓「解压出半截文件」。
MIN_BINARY = 20 * 1024 * 1024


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


# --------------------------------------------------------------------------
# 经确认后安装 FFmpeg
# --------------------------------------------------------------------------
def _download(url: str, dest: Path, on_progress=None) -> None:
    req = urllib.request.Request(url, headers={
        "User-Agent": "ShotCraft/1.0 (+https://github.com/K11987/Linc-Like)",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        tick = 4 * 1024 * 1024
        nxt = tick
        with open(dest, "wb") as f:
            while True:
                chunk = r.read(262144)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if on_progress and (done >= nxt or done == total):
                    on_progress(done, total)
                    nxt = done + tick
    if total and done != total:
        raise RuntimeError(f"下载不完整：只拿到 {done} / {total} 字节")


def _sane(path: Path, expected: int | None = None) -> None:
    """解压结果自检。半截文件在这里拦住，别等渲染时才炸。"""
    if not path.exists():
        raise RuntimeError(f"没解出 {path.name}")
    got = path.stat().st_size
    if expected is not None and got != expected:
        raise RuntimeError(f"{path.name} 解出来 {got} 字节，应为 {expected}（压缩包可能损坏）")
    if got < MIN_BINARY:
        raise RuntimeError(f"{path.name} 只有 {got // 1024} KB，明显不完整")


def _extract(archive: Path, kind: str, out: Path) -> None:
    """从压缩包里只挑 ffmpeg / ffprobe，其余一概不落地。"""
    want = {"ffmpeg", "ffprobe"}

    def _stem(member: str) -> str | None:
        stem = Path(member).name.lower().split(".")[0]
        return stem if stem in want else None

    def _emit(target: Path, src, size: int | None) -> None:
        with src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        _sane(target, size)

    if kind == "zip":
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if info.is_dir() or not _stem(info.filename):
                    continue
                stem = _stem(info.filename)
                _emit(out / (stem + ".exe" if os.name == "nt" else stem),
                      z.open(info), info.file_size)
    elif kind == "tgz":
        with tarfile.open(archive, "r:gz") as t:
            for m in t.getmembers():
                if not m.isfile() or not _stem(m.name):
                    continue
                src = t.extractfile(m)
                if src is not None:
                    _emit(out / (_stem(m.name) + ".exe" if os.name == "nt" else _stem(m.name)),
                          src, m.size)
    else:  # tarxz
        with tarfile.open(archive, "r:xz") as t:
            for m in t.getmembers():
                if not m.isfile() or not _stem(m.name):
                    continue
                src = t.extractfile(m)
                if src is not None:
                    _emit(out / (_stem(m.name) + ".exe" if os.name == "nt" else _stem(m.name)),
                          src, m.size)

    for p in out.iterdir():
        try:
            os.chmod(p, 0o755)
        except Exception:
            pass


def _clean_bin() -> None:
    for n in ("ffmpeg.exe", "ffprobe.exe", "ffmpeg", "ffprobe"):
        p = bin_dir() / n
        if p.exists():
            try:
                p.unlink()
            except Exception:
                pass


def _try_source(url: str, kind: str, on_progress, log) -> bool:
    d = bin_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = url.rsplit("/", 1)[-1]
    host = url.split("/")[2]
    log(f"  下载 {host} / {name}")
    try:
        with tempfile.TemporaryDirectory() as td:
            arc = Path(td) / name
            _download(url, arc, on_progress)
            _extract(arc, kind, d)
        exe = bin_dir() / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        ver = _version(exe) if exe.exists() else None
        if not ver:
            raise RuntimeError("ffmpeg 跑不起来")
        log(f"    可用：{ver}")
        return True
    except Exception as e:
        log(f"    这个源不行：{type(e).__name__}: {e}")
        _clean_bin()
        return False


def fetch_ffmpeg(on_progress=None, log=print) -> Path:
    """下载 FFmpeg 到 项目/.tools/bin。调用前必须已经得到用户同意。"""
    system = platform.system()
    if system == "Windows":
        sources, fallback = WIN_SOURCES, WIN_NPM_FALLBACK
    elif system == "Linux":
        sources, fallback = LINUX_SOURCES, []
    else:
        raise RuntimeError("macOS 用 Homebrew 装最省事：brew install ffmpeg")

    bin_dir().mkdir(parents=True, exist_ok=True)
    for url, kind in sources:
        if _try_source(url, kind, on_progress, log):
            activate()
            return bin_dir()

    if fallback:
        log("  官方源都不通，改用国内镜像（版本较旧，但能立刻用）")
        for url, kind in fallback:
            _try_source(url, kind, on_progress, log)
        exe = bin_dir() / "ffmpeg.exe"
        if exe.exists() and _version(exe):
            if not (bin_dir() / "ffprobe.exe").exists():
                log("    注意：只拿到 ffmpeg，没拿到 ffprobe，读时长会报错")
            activate()
            return bin_dir()

    _clean_bin()
    raise RuntimeError("自动安装没成功。手动来：" + install_hint())


def ask_yes(prompt: str) -> bool:
    """问一句 Y/n。默认不要，回车就是不装。"""
    try:
        if not sys.stdin.isatty():
            return False
    except Exception:
        return False
    print(prompt)
    try:
        ans = input("  [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return ans in ("y", "yes", "是")


def maybe_install_ffmpeg(on_progress=None, log=print) -> bool:
    """缺 FFmpeg 时问一句，同意才下。返回最终是否可用。"""
    activate()
    try:
        from . import ffmpeg as ff
        ff.ffmpeg()
        return True
    except Exception:
        pass

    target = bin_dir()
    if not ask_yes(
        "\n  这台机器上没有 FFmpeg，出片要用它。\n"
        f"  要我帮你下吗？约 114MB，只装在 {target}\n"
        "  不写系统目录、不改 PATH、不动注册表，删掉本项目就一起没了。"
    ):
        log("  好，那你自己装。命令在下面，装完重跑这条自检。")
        log(install_hint())
        return False

    def _bar(done, total):
        if total:
            print(f"\r     {done * 100 // total:3d}%  {done / 1048576:5.1f}/{total / 1048576:.1f} MB",
                  end="", flush=True)

    try:
        d = fetch_ffmpeg(on_progress=_bar, log=log)
        print()
        log(f"  装好了：{d}")
        return True
    except Exception as e:
        print()
        log(f"  没装成：{e}")
        return False


def python_hint() -> str:
    """Python 没法在进程里给自己装上，只能给命令。"""
    if platform.system() == "Windows":
        return ("winget install -e --id Python.Python.3.12\n"
                "  或去 https://www.python.org/downloads/ 下载，安装时勾上 Add python.exe to PATH")
    if platform.system() == "Darwin":
        return "brew install python@3.12"
    return "sudo apt install python3        # Debian / Ubuntu\nsudo dnf install python3        # Fedora / RHEL"
