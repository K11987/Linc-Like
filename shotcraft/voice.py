"""音轨：一条片子有四种处理声音的方式，全部本地 ffmpeg。

source  保留原片原声（默认，什么都不动）
tts     逐镜配音，没有配音的镜静音
mix     原声打底，只在有配音的时间段把原声压掉，再叠新配音（改一句就只换一句）
mute    不要声音

网页里改的是「字幕」，不是「声音」。字幕改了、声音没改，观众听到的还是旧台词 —
check.py 会把这种不一致挑出来。
"""
from __future__ import annotations

from pathlib import Path

from . import ffmpeg as ff

AUDIO_MODES = ("source", "tts", "mix", "mute")
VOICE_EXT = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg")


def voice_dir(root: str | Path) -> Path:
    d = Path(root) / "assets" / "voice"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_voice(root: str | Path, shot_id: int) -> Path | None:
    """一镜一段配音，文件名 shot_001.wav / 001.mp3 都认。"""
    d = voice_dir(root)
    stem = f"shot_{int(shot_id):03d}"
    for ext in VOICE_EXT:
        p = d / f"{stem}{ext}"
        if p.exists() and p.stat().st_size > 1000:
            return p
    for p in d.glob(f"*{int(shot_id):03d}*"):
        if p.suffix.lower() in VOICE_EXT and p.stat().st_size > 1000:
            return p
    return None


def collect(project: dict, root: str | Path) -> dict[int, Path]:
    got: dict[int, Path] = {}
    for s in project.get("shots", []):
        p = find_voice(root, int(s["id"]))
        if p:
            got[int(s["id"])] = p
    return got


def _total(project: dict) -> float:
    return sum(float(s["duration"]) for s in project["shots"])


def build_voice_track(project: dict, root: str | Path, out: Path) -> tuple[Path | None, list[int]]:
    """把所有逐镜配音按各自 start 摆到同一条时间轴上。

    用「静音段 + 配音段」依次 concat，长度天然等于整片时长。
    不用 adelay + apad + amix：那套写法在长片上会让 ffmpeg 一直编码静音、卡住不出。
    """
    voices = collect(project, root)
    if not voices:
        return None, []
    total = _total(project)
    order = [s for s in sorted(project["shots"], key=lambda x: x["id"]) if int(s["id"]) in voices]

    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    args: list[str] = []
    parts: list[str] = []
    labels: list[str] = []
    cursor = 0.0
    idx = 0

    def silence(sec: float):
        nonlocal idx
        if sec <= 0.01:
            return
        parts.append(f"aevalsrc=0:d={sec:.3f}:s=48000:c=stereo[g{idx}]")
        labels.append(f"[g{idx}]")
        idx += 1

    for s in order:
        sid = int(s["id"])
        start, dur = float(s["start"]), float(s["duration"])
        silence(max(0.0, start - cursor))
        args += ["-i", str(voices[sid])]
        n_in = len(args) // 2 - 1
        parts.append(
            f"[{n_in}:a]{fmt},apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=N/SR/TB[v{idx}]"
        )
        labels.append(f"[v{idx}]")
        idx += 1
        cursor = start + dur
    silence(max(0.0, total - cursor))

    if not labels:
        return None, []
    chain = ";".join(parts) + f";{''.join(labels)}concat=n={len(labels)}:v=0:a=1[a]"
    ff.run([
        *args, "-filter_complex", chain, "-map", "[a]",
        "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", str(out),
    ])
    return out, [int(s["id"]) for s in order]


def build_base_track(project: dict, root: str | Path, cuts: list[tuple[float, float]], out: Path) -> Path | None:
    """原声打底，但在 cuts 这些时间段静音，给配音腾位置。"""
    src = project["source"]["path"]
    total = _total(project)
    expr = "0" if not cuts else "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in cuts)
    ff.run([
        "-i", str(src), "-af", f"volume=0:enable='{expr}':eval=frame",
        "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", str(out),
    ])
    return out


def apply_audio(project: dict, root: str | Path, silent_video: Path, out_path: Path) -> dict:
    """把画面轨和音轨合起来，返回这次到底用了什么声音。"""
    spec = project.get("spec", {})
    audio = spec.get("audio") or {}
    mode = audio.get("mode") or "source"
    if mode not in AUDIO_MODES:
        mode = "source"
    total = _total(project)
    work = Path(root) / "build"
    work.mkdir(parents=True, exist_ok=True)
    report = {"mode": mode, "voiced_shots": [], "note": ""}

    if mode == "mute":
        ff.run([
            "-i", str(silent_video), "-an", "-c:v", "copy", "-t", f"{total:.3f}", str(out_path),
        ])
        report["note"] = "整片静音"
        return report

    if mode in ("tts", "mix"):
        vt, ids = build_voice_track(project, root, work / "voice.m4a")
        report["voiced_shots"] = ids
        if vt is None:
            mode = "source"
            report["note"] = "没有任何逐镜配音，退回原声"
        elif mode == "tts":
            ff.run([
                "-i", str(silent_video), "-i", str(vt),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total:.3f}", str(out_path),
            ])
            report["note"] = f"用 {len(ids)} 段逐镜配音，其余镜头静音"
            return report
        else:
            cuts: list[tuple[float, float]] = []
            for s in project["shots"]:
                if int(s["id"]) in ids:
                    a = max(0.0, float(s["start"]) - 0.03)
                    b = min(total, float(s["end"]) + 0.03)
                    cuts.append((a, b))
            base = build_base_track(project, root, cuts, work / "base.m4a")
            ff.run([
                "-i", str(silent_video), "-i", str(base), "-i", str(vt),
                "-map", "0:v:0", "-filter_complex",
                "[1:a][2:a]amix=inputs=2:normalize=0:dropout_transition=0[a]",
                "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total:.3f}", str(out_path),
            ])
            report["note"] = f"原声打底，{len(ids)} 段配音盖在上面"
            return report

    has_audio = bool(project["source"].get("has_audio"))
    if has_audio:
        ff.run([
            "-i", str(silent_video), "-i", str(project["source"]["path"]),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-t", f"{total:.3f}", str(out_path),
        ])
        report["note"] = "沿用原片音轨"
    else:
        ff.run(["-i", str(silent_video), "-c", "copy", "-t", f"{total:.3f}", str(out_path)])
        report["mode"] = "mute"
        report["note"] = "源片本来就没有声音"
    return report
