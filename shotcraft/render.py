"""成片引擎：逐镜渲染 → 拼接 → 盖音轨。全程本地 ffmpeg，不调用任何云服务。"""
from __future__ import annotations

import math
import shutil
import subprocess
import time
from pathlib import Path

from . import ffmpeg as ff

ZOOM_MAX = 1.08  # 静态图推拉幅度


def _fmt(v: float) -> str:
    return f"{v:.3f}"


def _wrap(text: str, limit: int = 14) -> str:
    """中文按字数折行，英文按词。"""
    text = (text or "").strip()
    if not text:
        return ""
    if len(text) <= limit:
        return text
    lines, buf = [], ""
    for ch in text:
        if ch in "，。！？、；： " and len(buf) >= limit - 2:
            lines.append(buf + ("" if ch in "，。！？、；：" else ""))
            buf = ""
            continue
        buf += ch
        if len(buf) >= limit:
            lines.append(buf)
            buf = ""
    if buf:
        lines.append(buf)
    return "\n".join(lines)


def _base_scale(w: int, h: int) -> str:
    """统一到目标画幅，等比放大后裁切，避免变形。"""
    return (
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
        f"crop={w * 2}:{h * 2},scale={w}:{h},setsar=1"
    )


def _subtitle_filter(project: dict, shot: dict, textfile: str | None) -> str:
    sub = project["spec"].get("subtitle", {})
    if not textfile:
        return ""
    size = int(shot.get("subtitle_size") or sub.get("size", 52))
    y = float(shot.get("subtitle_y") or sub.get("y", 0.503))
    border = int(sub.get("border", 3))
    font = ff.find_font().replace("\\", "/").replace(":", "\\:")
    return (
        f",drawtext=fontfile='{font}':textfile='{textfile}':fontsize={size}:"
        f"fontcolor={sub.get('color', 'white')}:borderw={border}:bordercolor=black@0.8:"
        f"line_spacing=10:x=(w-text_w)/2:y=h*{y}-text_h/2"
    )


def _want_subtitle(project: dict, shot: dict) -> bool:
    """原片保留的镜头本来就有烧字，默认不再叠一层，避免双字幕。"""
    sub = project["spec"].get("subtitle", {})
    if not sub.get("enabled", True) or not (shot.get("line") or "").strip():
        return False
    mode = sub.get("mode", "auto")
    if mode == "off":
        return False
    if mode == "auto" and shot.get("action", "keep") == "keep":
        return False
    return True


def _seg_keep(project: dict, shot: dict, out: Path, build: Path, vf_extra: str) -> None:
    src = project["source"]["path"]
    dur = float(shot["duration"])
    # -to 落在非整帧位置时会少最后一帧，用克隆帧补齐，保证每镜帧数精确、全片不漂移
    ff.run([
        "-ss", _fmt(shot["start"]), "-to", _fmt(shot["end"]), "-i", src,
        "-vf", _base_scale(project["spec"]["width"], project["spec"]["height"])
               + f",fps={project['spec']['fps']},tpad=stop_mode=clone:stop_duration=2,format=yuv420p" + vf_extra,
        "-frames:v", str(max(1, round(dur * project["spec"]["fps"]))),
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        str(out),
    ], cwd=build)


def _seg_still(project: dict, shot: dict, out: Path, build: Path, img: Path, vf_extra: str) -> None:
    w, h, fps = project["spec"]["width"], project["spec"]["height"], project["spec"]["fps"]
    frames = max(1, round(float(shot["duration"]) * fps))
    rate = ZOOM_MAX - 1.0
    zexpr = f"min(1.0+{rate}/{frames}*on,{ZOOM_MAX})"
    zoompan = (
        f"zoompan=z='{zexpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d=1:s={w}x{h}:fps={fps}"
    )
    # 图片输入的帧率必须显式给 30，否则 image2 默认 25fps，输出帧数会少一截、全片时长漂移
    ff.run([
        "-loop", "1", "-framerate", str(fps), "-t", _fmt(float(shot["duration"]) + 0.3), "-i", str(img),
        "-vf", f"{_base_scale(w, h)},{zoompan},format=yuv420p" + vf_extra,
        "-frames:v", str(frames),
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        str(out),
    ], cwd=build)


def _seg_clip(project: dict, shot: dict, out: Path, build: Path, clip: Path, vf_extra: str) -> None:
    w, h, fps = project["spec"]["width"], project["spec"]["height"], project["spec"]["fps"]
    frames = max(1, round(float(shot["duration"]) * fps))
    ff.run([
        "-i", str(clip),
        "-vf", _base_scale(w, h) + f",fps={fps},format=yuv420p,tpad=stop_mode=clone:stop_duration=5" + vf_extra,
        "-frames:v", str(frames),
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        str(out),
    ], cwd=build)


def _seg_blank(project: dict, shot: dict, out: Path, build: Path) -> None:
    w, h, fps = project["spec"]["width"], project["spec"]["height"], project["spec"]["fps"]
    dur = float(shot["duration"])
    ff.run([
        "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={fps}:d={_fmt(dur)}",
        "-frames:v", str(max(1, round(dur * fps))),
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        str(out),
    ], cwd=build)


def render(root: str | Path, out_path: str | Path | None = None, on_progress=None, force: bool = False) -> dict:
    from . import project as pj
    from . import check as ck
    from . import voice as vo

    root = Path(root)
    project = pj.load(root)
    spec = project["spec"]

    # 出片前先自检：有时间轴断裂、图丢了、字幕跑出画面这类硬伤，默认不往下渲
    chk = ck.precheck(project, root)
    if not chk["ok"] and not force:
        return {
            "ok": False,
            "blocked": chk,
            "output": None,
            "message": "自检没通过，先改这些问题（改完重试；确定要强出加 --force）",
        }

    build = root / "build"
    if build.exists():
        shutil.rmtree(build)
    build.mkdir(parents=True)

    shots = [s for s in project["shots"] if s.get("action") != "skip" or True]
    shots.sort(key=lambda s: s["id"])
    total = len(shots)
    segs: list[Path] = []
    skipped: list[int] = []
    missing: list[dict] = []

    def tick(i: int, msg: str):
        if on_progress:
            on_progress({"done": i, "total": total, "message": msg})

    for i, shot in enumerate(shots, 1):
        sid = int(shot["id"])
        action = shot.get("action", "keep")
        tick(i - 1, f"镜头 {sid}（{action}）")
        out = build / f"{i:02d}_shot{sid:03d}.mp4"

        if action == "skip":
            _seg_blank(project, shot, out, build)
            skipped.append(sid)
            segs.append(out)
            continue

        text = _wrap(shot.get("line") or "")
        textfile = None
        if _want_subtitle(project, shot):
            textfile = f"sub_{i:02d}.txt"
            (build / textfile).write_text(text, encoding="utf-8")
        vf_extra = _subtitle_filter(project, shot, textfile)

        try:
            if action == "still":
                img = (shot.get("stills") or [None])[0]
                if not img:
                    raise FileNotFoundError(f"镜头 {sid} 标了 still 但没有图")
                _seg_still(project, shot, out, build, Path(img), vf_extra)
            elif action == "clip":
                clip = shot.get("clip")
                if not clip:
                    raise FileNotFoundError(f"镜头 {sid} 标了 clip 但没有视频")
                _seg_clip(project, shot, out, build, Path(clip), vf_extra)
            else:
                _seg_keep(project, shot, out, build, vf_extra)
        except Exception as e:  # 单镜失败不拖垮整片，退回原片
            missing.append({"id": sid, "action": action, "error": str(e)[:300]})
            textfile2 = None
            if _want_subtitle(project, shot):
                textfile2 = f"sub_{i:02d}_fb.txt"
                (build / textfile2).write_text(text, encoding="utf-8")
            _seg_keep(project, shot, out, build, _subtitle_filter(project, shot, textfile2))
        segs.append(out)
        tick(i, f"镜头 {sid} 完成")

    # 拼接
    lst = build / "list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in segs), encoding="utf-8")
    silent = build / "silent.mp4"
    ff.run(["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", str(silent)], cwd=build)

    # 音轨
    dur = sum(float(s["duration"]) for s in shots)
    if not out_path:
        # 默认输出绝不能和源片同名：否则第二次出片会切"上一版的成片"，
        # 字幕叠两层、音轨被处理两遍，一次比一次糊
        name = project.get("name") or "final"
        src = project.get("source", {}).get("path") or ""
        src_p = Path(src)
        if not src_p.is_absolute() and src:
            src_p = (root / src_p)
        cand = root / "out" / f"{name}.mp4"
        try:
            clash = bool(src) and src_p.exists() and cand.resolve() == src_p.resolve()
        except Exception:
            clash = False
        out_path = (root / "out" / f"{name}_改.mp4") if clash else cand
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tick(total, "合音轨")

    audio_report = vo.apply_audio(project, root, silent, out_path)

    info = ff.probe(out_path)
    post = ck.postcheck(out_path, project)
    result = {
        "ok": True,
        "output": str(out_path),
        "duration": info["duration"],
        "planned_duration": round(dur, 3),
        "size": info["size"],
        "skipped": skipped,
        "fallbacks": missing,
        "audio": audio_report,
        "precheck": chk["counts"],
        "postcheck": post,
        "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (root / "render_report.json").write_text(
        __import__("json").dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    tick(total, "完成")
    return result


def render_single(project: dict, shot: dict, out_dir: str | Path) -> Path:
    """只渲一个镜头，给 H5 的「看这一镜」用。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    build = out_dir / "_build"
    build.mkdir(exist_ok=True)
    out = out_dir / f"{int(shot['id'])}.mp4"
    text = _wrap(shot.get("line") or "")
    textfile = None
    if _want_subtitle(project, shot):
        textfile = f"ps_{int(shot['id'])}.txt"
        (build / textfile).write_text(text, encoding="utf-8")
    vf_extra = _subtitle_filter(project, shot, textfile)
    action = shot.get("action", "keep")
    if action == "still" and (shot.get("stills") or []):
        _seg_still(project, shot, out, build, Path(shot["stills"][0]), vf_extra)
    elif action == "clip" and shot.get("clip"):
        _seg_clip(project, shot, out, build, Path(shot["clip"]), vf_extra)
    elif action == "skip":
        _seg_blank(project, shot, out, build)
    else:
        _seg_keep(project, shot, out, build, vf_extra)
    return out
