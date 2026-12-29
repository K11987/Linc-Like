"""音轨：一条片子有四种处理声音的方式，全部本地 ffmpeg。

source  保留原片原声（默认，什么都不动）
tts     逐镜配音，没有配音的镜静音
mix     原声保留，但上传了配音的那几镜「原声整段静音 + 换上新配音」
mute    不要声音

音量统一是两层，缺一层就会"忽大忽小"：
  1. 每条配音先各自拉到同一个响度（-16 LUFS），不管用户给的是手机录的还是 TTS 合成的
  2. 成片最后整体再过一遍到 -14 LUFS，并压住峰值不爆音
用 volume + alimiter 而不是 loudnorm，因为 loudnorm 会重采样、改变长度，会毁掉毫秒级对齐。
"""
from __future__ import annotations

import re
from pathlib import Path

from . import ffmpeg as ff

AUDIO_MODES = ("source", "tts", "mix", "mute")
VOICE_EXT = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus")

TARGET_VOICE_LUFS = -16.0   # 每条配音的目标响度
TARGET_MIX_LUFS = -14.0     # 成片目标响度（短视频通用）
LIMIT_LINEAR = 0.84         # 峰值上限，约 -1.5 dBTP
GAIN_CAP = 24.0             # 单次提/降不超过 24dB，避免把底噪拉爆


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


# ---------------- 响度 ----------------

def measure_lufs(path: str | Path) -> float | None:
    """用 loudnorm 的分析模式量一下整体响度（只读，不产出文件）。"""
    try:
        cmd = [ff.ffmpeg(), "-hide_banner", "-nostdin", "-i", str(path),
               "-af", "loudnorm=I=-16:print_format=json", "-f", "null", "-"]
        r = __import__("subprocess").run(cmd, capture_output=True, text=True,
                                         encoding="utf-8", errors="replace", timeout=300)
        m = re.search(r'"input_i"\s*:\s*"(-?\d+(?:\.\d+)?)"', r.stderr or "")
        if not m:
            return None
        v = float(m.group(1))
        return v if v > -99 else None
    except Exception:
        return None


def scan_levels(path: str | Path) -> list[tuple[float, float]]:
    """一次解码全片，返回 [(时刻秒, 这段的 RMS dB)]，用来做逐镜音量表。

    比一镜一镜单独截取快得多（全片只解一次），粒度约 0.4 秒。
    """
    try:
        cmd = [ff.ffmpeg(), "-hide_banner", "-nostdin", "-i", str(path), "-vn",
               "-af", "astats=metadata=1:reset=1,"
                      "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-",
               "-f", "null", "-"]
        r = __import__("subprocess").run(cmd, capture_output=True, text=True,
                                         encoding="utf-8", errors="replace", timeout=600)
        rows: list[tuple[float, float]] = []
        t: float | None = None
        for line in (r.stdout or "").splitlines():
            m = re.match(r"frame:\d+\s+pts:\S+\s+pts_time:(-?[\d.]+)", line.strip())
            if m:
                t = float(m.group(1))
                continue
            m = re.search(r"RMS_level=(-?[\d.]+|-inf)", line)
            if m and t is not None:
                v = m.group(1)
                rows.append((t, -120.0 if v == "-inf" else float(v)))
        return rows
    except Exception:
        return []


def talk_level(path: str | Path) -> float | None:
    """说话时的电平：全片按 ~0.4s 切片，取前 10% 高的那档的 90 分位。

    比整体 LUFS 更贴"人听着有多大声"—— 整体 LUFS 会把片中的长停顿算进去，
    原声口播测出来常常比实际说话低 4~7dB，照着它对齐，配音就会明显偏轻。
    """
    rows = scan_levels(path)
    vals = sorted(v for _, v in rows if v > -70)
    if not vals:
        return None
    i = int(len(vals) * 0.9) - 1
    return vals[max(0, min(i, len(vals) - 1))]


def normalize_voice(src: Path, dst: Path, target: float = TARGET_VOICE_LUFS) -> tuple[Path, float]:
    """把一条配音拉到目标电平，顺手统一采样率和声道。

    返回（文件, 实际用了多少 dB 增益）。量不出响度就原样转格式，不动音量。
    """
    i = talk_level(src)
    if i is None:
        i = measure_lufs(src)
    gain = 0.0 if i is None else max(-GAIN_CAP, min(GAIN_CAP, target - i))
    af = f"volume={gain:.2f}dB,alimiter=limit={LIMIT_LINEAR}:level=false:latency=1"
    ff.run([
        "-i", str(src), "-af", af,
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
    ])
    return dst, round(gain, 2)


def finalize_loudness(src: Path, dst: Path, target: float = TARGET_MIX_LUFS) -> dict:
    """成片整体过一遍响度：画面直接 copy，只动音轨，长度不变。"""
    i = measure_lufs(src)
    if i is None:
        ff.run(["-i", str(src), "-c", "copy", str(dst)])
        return {"lufs_before": None, "gain": 0.0, "lufs_target": target, "note": "没有音轨"}
    gain = max(-GAIN_CAP, min(GAIN_CAP, target - i))
    ff.run([
        "-i", str(src), "-c:v", "copy",
        "-af", f"volume={gain:.2f}dB,alimiter=limit={LIMIT_LINEAR}:level=false:latency=1",
        "-c:a", "aac", "-b:a", "192k", str(dst),
    ])
    return {"lufs_before": round(i, 1), "gain": round(gain, 2), "lufs_target": target}


# ---------------- 拼音轨 ----------------

def build_voice_track(project: dict, root: str | Path, out: Path) -> tuple[Path | None, list[int], dict]:
    """把所有逐镜配音按各自 start 摆到同一条时间轴上。

    用「静音段 + 配音段」依次 concat，长度天然等于整片时长。
    不用 adelay + apad + amix：那套写法在长片上会让 ffmpeg 一直编码静音、卡住不出。
    """
    voices = collect(project, root)
    if not voices:
        return None, [], {}
    root = Path(root)
    total = _total(project)
    order = [s for s in sorted(project["shots"], key=lambda x: x["id"]) if int(s["id"]) in voices]

    norm_dir = root / "build" / "norm"
    norm_dir.mkdir(parents=True, exist_ok=True)
    # 配音对齐到原片自己的说话电平：原片说话大概多大声，新配音就调成多大声
    target = TARGET_VOICE_LUFS
    src_path = (project.get("source") or {}).get("path") or ""
    try:
        if src_path and Path(src_path).exists():
            tl = talk_level(src_path)
            if tl is not None:
                target = tl
    except Exception:
        pass
    gains: dict[int, float] = {}
    normalized: dict[int, Path] = {}
    for s in order:
        sid = int(s["id"])
        src = voices[sid]
        dst = norm_dir / f"v_{sid:03d}.wav"
        p, g = normalize_voice(src, dst, target)
        normalized[sid] = p
        gains[sid] = g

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
        args += ["-i", str(normalized[sid])]
        n_in = len(args) // 2 - 1
        parts.append(
            f"[{n_in}:a]{fmt},apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=N/SR/TB[v{idx}]"
        )
        labels.append(f"[v{idx}]")
        idx += 1
        cursor = start + dur
    silence(max(0.0, total - cursor))

    if not labels:
        return None, [], {}
    chain = ";".join(parts) + f";{''.join(labels)}concat=n={len(labels)}:v=0:a=1[a]"
    ff.run([
        *args, "-filter_complex", chain, "-map", "[a]",
        "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", str(out),
    ])
    return out, [int(s["id"]) for s in order], gains, round(target, 1)


def build_base_track(project: dict, root: str | Path, cuts: list[tuple[float, float]], out: Path) -> Path | None:
    """原声打底，但在 cuts 这些时间段整段静音，给配音腾位置。

    不用 volume 的 enable 表达式：某些源的音频帧时间戳不规整时，带表达式的 volume
    会让 ffmpeg 编到结尾就不退出（CPU 拉满、文件只写一半）。
    改成「静音段 + 原声保留段」逐段 atrim 再 concat，纯绝对时间，不看帧戳。
    """
    src = project["source"]["path"]
    total = _total(project)

    merged: list[tuple[float, float]] = []
    for a, b in sorted(cuts):
        a, b = max(0.0, a), min(total, b)
        if merged and a <= merged[-1][1] + 0.02:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    keep: list[tuple[float, float]] = []
    cur = 0.0
    for a, b in merged:
        if a - cur > 0.01:
            keep.append((cur, a))
        cur = max(cur, b)
    if total - cur > 0.01:
        keep.append((cur, total))

    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    # 原声一个采样都不动 —— 只转格式。配音会被对齐到它的说话电平，
    # 所以 mix 出来两者一样大声，而原片的自然起伏全保留
    fmt_gain = f"{fmt}"

    parts: list[str] = []
    labels: list[str] = []
    idx = 0

    if not keep:  # 整片都被配音占了，就是一条静音
        ff.run(["-f", "lavfi", "-i", f"aevalsrc=0:d={total:.3f}:s=48000:c=stereo",
                "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", str(out)])
        return out

    # 同一个输入 pad 只能被消费一次，先 asplit 出来
    n = len(keep)
    if n == 1:
        parts.append(f"[0:a]{fmt_gain}[s0]")
        src_pads = ["[s0]"]
    else:
        outs = "".join(f"[s{i}]" for i in range(n))
        parts.append(f"[0:a]{fmt_gain},asplit={n}{outs}")
        src_pads = [f"[s{i}]" for i in range(n)]

    cursor = 0.0
    for i, (a, b) in enumerate(keep):
        if a - cursor > 0.01:
            parts.append(f"aevalsrc=0:d={a - cursor:.3f}:s=48000:c=stereo[g{idx}]")
            labels.append(f"[g{idx}]")
            idx += 1
        parts.append(f"{src_pads[i]}atrim=start={a:.3f}:end={b:.3f},asetpts=N/SR/TB[k{idx}]")
        labels.append(f"[k{idx}]")
        idx += 1
        cursor = b
    if total - cursor > 0.01:
        parts.append(f"aevalsrc=0:d={total - cursor:.3f}:s=48000:c=stereo[g{idx}]")
        labels.append(f"[g{idx}]")
        idx += 1

    chain = ";".join(parts) + f";{''.join(labels)}concat=n={len(labels)}:v=0:a=1[a]"
    ff.run([
        "-i", str(src), "-filter_complex", chain, "-map", "[a]",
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
    report = {"mode": mode, "voiced_shots": [], "note": "", "gains": {}}
    tmp = work / "_audio_tmp.mp4"

    if mode == "mute":
        ff.run(["-i", str(silent_video), "-an", "-c:v", "copy",
                "-t", f"{total:.3f}", str(out_path)])
        report["note"] = "整片静音"
        return report

    if mode in ("tts", "mix"):
        vt, ids, gains, target = build_voice_track(project, root, work / "voice.m4a")
        report["voiced_shots"] = ids
        report["gains"] = gains
        report["voice_target_db"] = target
        capped = [sid for sid, g in gains.items() if abs(g) >= GAIN_CAP - 0.01]
        if capped:
            report["gain_capped"] = capped
        if vt is None:
            mode = "source"
            report["mode"] = "source"
            report["note"] = "没有任何逐镜配音，退回原声"
        elif mode == "tts":
            ff.run([
                "-i", str(silent_video), "-i", str(vt),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total:.3f}", str(tmp),
            ])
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
                "-t", f"{total:.3f}", str(tmp),
            ])
            report["note"] = f"原声保留，{len(ids)} 镜的原声整段静音并换上新配音"
        if report.get("gain_capped"):
            tip = f"；镜 {report['gain_capped']} 的配音太轻，提满 {GAIN_CAP:.0f}dB 还差一截，建议重录"
            report["note"] = (report.get("note") or "") + tip

    if mode == "source":
        has_audio = bool(project["source"].get("has_audio"))
        if has_audio:
            ff.run([
                "-i", str(silent_video), "-i", str(project["source"]["path"]),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{total:.3f}", str(tmp),
            ])
            report["note"] = report["note"] or "沿用原片音轨"
        else:
            ff.run(["-i", str(silent_video), "-c", "copy", "-t", f"{total:.3f}", str(tmp)])
            report["mode"] = "mute"
            report["note"] = "源片本来就没有声音"
            ff.run(["-i", str(tmp), "-an", "-c:v", "copy", str(out_path)])
            return report

    report["loudness"] = finalize_loudness(tmp, out_path)
    if mode == "tts":
        report["note"] = f"整片用 {len(report['voiced_shots'])} 段配音，其余镜头静音"
        if report.get("gain_capped"):
            report["note"] += (f"；镜 {report['gain_capped']} 的配音太轻，"
                               f"提满 {GAIN_CAP:.0f}dB 还差一截，建议重录")
    return report
