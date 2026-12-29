"""出片自检：渲染前把硬伤挑出来，渲染后再验一遍成品。

用户最关心三件事：画面会不会跳/卡、字幕会不会溢出去、声音和画面对不对得上。
这里逐项查，每条都带镜号，能直接定位去改。
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import ffmpeg as ff
from . import voice as vo

GAP_TOL = 0.02          # 镜头之间允许的缝隙/重叠（秒）
DUR_TOL = 0.12          # 成片与计划允许的时长差
LINE_MAX = 28           # 两行 x 14 字，超过就可能溢出画面
LINE_COLS = 14


def _add(bucket: list, level: str, code: str, msg: str, shot: int | None = None):
    bucket.append({"level": level, "code": code, "shot": shot, "msg": msg})


def probe_audio_duration(path: str | Path) -> float:
    r = subprocess.run(
        [ff.ffprobe(), "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=duration", "-print_format", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return 0.0
    import json as _j
    try:
        st = _j.loads(r.stdout).get("streams") or [{}]
        return float(st[0].get("duration") or 0)
    except Exception:
        return 0.0


def peak_dbfs(path: str | Path) -> float | None:
    """量峰值。超过 -1dB 就有爆音风险。"""
    try:
        r = subprocess.run(
            [ff.ffmpeg(), "-hide_banner", "-nostdin", "-i", str(path),
             "-af", "astats=metadata=1:reset=0", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
        vals = re.findall(r"Peak level dB:\s*(-?\d+(?:\.\d+)?)", r.stderr or "")
        return max(float(v) for v in vals) if vals else None
    except Exception:
        return None


def precheck(project: dict, root: str | Path) -> dict:
    """渲染前检查。error 挡住出片，warn 提示风险，info 只是告知。"""
    root = Path(root)
    errors: list[dict] = []
    warns: list[dict] = []
    infos: list[dict] = []
    shots = sorted(project.get("shots", []), key=lambda s: int(s["id"]))
    spec = project.get("spec", {})
    fps = float(spec.get("fps") or 30)
    w, h = int(spec.get("width") or 0), int(spec.get("height") or 0)
    sub = spec.get("subtitle", {}) or {}
    audio = spec.get("audio", {}) or {}

    if not shots:
        _add(errors, "error", "no_shot", "工程里一个镜头都没有")

    # ---------- 时间轴 ----------
    ids = [int(s["id"]) for s in shots]
    for a, b in zip(ids, ids[1:]):
        if b != a + 1:
            _add(warns, "warn", "id_gap", f"镜号不连续：{a} 后面是 {b}", b)
    for s in shots:
        sid = int(s["id"])
        d = float(s.get("duration") or 0)
        if d < 2.0 / fps:
            _add(errors, "error", "shot_too_short", f"镜头 {sid} 只有 {d:.3f}s，不到 2 帧，会闪一下", sid)
    for a, b in zip(shots, shots[1:]):
        gap = float(b["start"]) - float(a["end"])
        if gap > GAP_TOL:
            _add(errors, "error", "timeline_gap",
                 f"镜头 {a['id']} 结束 {float(a['end']):.2f}s 到镜头 {b['id']} 开始 "
                 f"{float(b['start']):.2f}s 之间有 {gap:.3f}s 空档，画面会顿一下、音轨会错位", int(b["id"]))
        elif gap < -GAP_TOL:
            _add(warns, "warn", "timeline_overlap",
                 f"镜头 {a['id']} 和 {b['id']} 重叠 {-gap:.3f}s", int(b["id"]))
        if float(a["start"]) >= float(a["end"]):
            _add(errors, "error", "bad_range", f"镜头 {a['id']} 起止时间反了", int(a["id"]))

    total = sum(float(s.get("duration") or 0) for s in shots)
    src_dur = float(project.get("source", {}).get("duration") or 0)
    if src_dur and abs(total - src_dur) > DUR_TOL:
        _add(infos, "info", "total_diff",
             f"成片计划 {total:.2f}s，原片 {src_dur:.2f}s，差 {total - src_dur:+.2f}s（删镜/加镜属正常）")

    # ---------- 字幕 ----------
    for s in shots:
        sid = int(s["id"])
        line = (s.get("line") or "").strip()
        if line:
            if len(line) > LINE_MAX:
                _add(warns, "warn", "line_too_long",
                     f"镜头 {sid} 字幕 {len(line)} 字，会排成三行以上、压到画面主体，建议 ≤{LINE_MAX} 字", sid)
            if "  " in line or line.startswith(" ") or line.endswith(" "):
                _add(infos, "info", "line_space", f"镜头 {sid} 台词有多余空格", sid)
            if any(u in line for u in "，。！？；：") and len(line) > LINE_COLS:
                _add(infos, "info", "line_punct",
                     f"镜头 {sid} 台词带标点且较长，折行后可能不好看，可只留最后一行的句号", sid)
        y = float(s.get("subtitle_y") or sub.get("y") or 0.5)
        if not (0.08 <= y <= 0.90):
            _add(errors, "error", "subtitle_out",
                 f"镜头 {sid} 字幕高度 {y:.3f} 跑到画面外了（应在 0.08~0.90）", sid)
        if (s.get("action") in ("still", "clip")) and not line:
            _add(warns, "warn", "no_line",
                 f"镜头 {sid} 换成了新画面但没写台词，这一段会没有字幕（原片那句被盖掉了）", sid)

    # ---------- 画面素材 ----------
    last_img = None
    for s in shots:
        sid = int(s["id"])
        act = s.get("action", "keep")
        if act == "still":
            imgs = [i for i in (s.get("stills") or []) if i]
            if not imgs:
                _add(errors, "error", "still_no_image", f"镜头 {sid} 设成换图，但没指定图片", sid)
            else:
                p = Path(imgs[0])
                if not p.exists():
                    _add(errors, "error", "image_missing", f"镜头 {sid} 的图不存在：{p}", sid)
                else:
                    if last_img and str(p) == last_img:
                        _add(warns, "warn", "image_repeat",
                             f"镜头 {sid} 和上一镜用了同一张图，连着两镜一样会像卡住了", sid)
                    last_img = str(p)
                    try:
                        pi = ff.probe(p)
                        if w and h and pi["width"] and pi["height"]:
                            r_img = pi["width"] / pi["height"]
                            r_tgt = w / h
                            if max(r_img, r_tgt) / min(r_img, r_tgt) > 1.6:
                                _add(warns, "warn", "image_ratio",
                                     f"镜头 {sid} 的图是 {pi['width']}x{pi['height']}，跟成片 {w}x{h} 比例差太多，"
                                     f"会被裁掉一大块（人可能被裁掉头）", sid)
                    except Exception:
                        pass
        elif act == "clip":
            c = s.get("clip")
            if not c:
                _add(errors, "error", "clip_missing", f"镜头 {sid} 设成换视频，但没指定文件", sid)
            elif not Path(c).exists():
                _add(errors, "error", "clip_missing", f"镜头 {sid} 的视频不存在：{c}", sid)
            elif last_img:
                last_img = None

    # ---------- 声音 ----------
    mode = audio.get("mode") or "source"
    if mode not in vo.AUDIO_MODES:
        _add(errors, "error", "audio_mode", f"声音模式 {mode} 不认识，只能是 {', '.join(vo.AUDIO_MODES)}")
    has_audio = bool(project.get("source", {}).get("has_audio"))
    if mode == "source" and not has_audio:
        _add(warns, "warn", "no_source_audio", "源片没有音轨，成片会全程无声")

    # 源片如果是从 out/ 里拿的成片，等于在成片上再改一遍：字幕叠两层、画面二次压缩
    src_path = (project.get("source") or {}).get("path") or ""
    if src_path and Path(src_path).parent.name.lower() == "out":
        _add(warns, "warn", "source_is_output",
             "源片在 out/ 目录里，看着像是一版已经出过的成片 —— 拿它当源会字幕叠两层、"
             "画面再压一次。建议换回原始素材", None)
    voices = vo.collect(project, root)
    if voices and mode == "source":
        _add(warns, "warn", "voice_ignored",
             f"有 {len(voices)} 段配音，但声音方案是「保留原声」—— 这些配音不会生效，"
             f"听起来还是原片那句话", None)
    if mode in ("tts", "mix"):
        silent_shots = [int(s["id"]) for s in shots if int(s["id"]) not in voices]
        if not voices:
            _add(errors, "error", "no_voice",
                 f"声音模式是 {mode}，但一段配音都没找到（放到 assets/voice/shot_001.wav）")
        elif silent_shots:
            lvl = "error" if mode == "tts" else "info"
            _add({"error": errors, "info": infos}[lvl], lvl, "voice_partial",
                 f"这些镜头没有配音：{silent_shots}" + ("，会变成静音" if mode == "tts" else "，沿用原声"), None)

    # 配音本身的质量：不管当前用哪种声音方案都查，免得等出片才发现
    voice_levels: dict[int, float] = {}
    for sid, p in voices.items():
        shot = next((x for x in shots if int(x["id"]) == sid), None)
        if not shot:
            continue
        vd = probe_audio_duration(p)
        sd = float(shot["duration"])
        if vd and vd > sd + 0.15:
            _add(warns, "warn", "voice_too_long",
                 f"镜头 {sid} 配音 {vd:.2f}s 比画面 {sd:.2f}s 长，后半句会被下一镜切掉", sid)
        lv = vo.talk_level(p)
        if lv is None:
            lv = vo.measure_lufs(p)
        if lv is not None:
            voice_levels[sid] = lv

    # 配音之间互相比，找最响的那条当基准 —— 出片时所有配音都会对齐到原声的说话电平，
    # 所以这里只提示"彼此差多少"，不再拿固定的 -16 LUFS 说事
    if len(voice_levels) >= 1:
        top = max(voice_levels.values())
        for sid, lv in sorted(voice_levels.items()):
            g = top - lv
            if g > vo.GAIN_CAP - 2:
                _add(warns, "warn", "voice_gain_big",
                     f"镜头 {sid} 配音比别的镜轻 {g:.0f}dB，要提这么多才能拉平，"
                     f"底噪会一起放大 —— 建议重录或换个音源", sid)
            elif g > 6:
                _add(infos, "info", "voice_gain",
                     f"镜头 {sid} 配音比别的镜轻 {g:.0f}dB，出片时会自动提上来对齐原声", sid)

    # 字幕改了、声音没改 —— 这是最容易翻车的地方
    for s in shots:
        sid = int(s["id"])
        line = (s.get("line") or "").strip()
        said = (s.get("voice") or "").strip()
        if line and said and line != said and sid not in voices:
            _add(warns, "warn", "line_voice_mismatch",
                 f"镜头 {sid} 字幕是「{line}」，但声音还是原片那句「{said}」，观众听到的和看到的不一样", sid)

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warns,
        "infos": infos,
        "counts": {"error": len(errors), "warn": len(warns), "info": len(infos)},
        "summary": f"{len(errors)} 个必须改，{len(warns)} 个建议改，{len(infos)} 条提示",
    }


def postcheck(out_path: str | Path, project: dict) -> dict:
    """渲染完再验一遍成品。"""
    out_path = Path(out_path)
    errors: list[dict] = []
    warns: list[dict] = []
    infos: list[dict] = []
    info = ff.probe(out_path)
    spec = project.get("spec", {})
    planned = sum(float(s.get("duration") or 0) for s in project.get("shots", []))
    mode = (spec.get("audio") or {}).get("mode") or "source"

    if abs(info["duration"] - planned) > DUR_TOL:
        _add(errors, "error", "dur_drift",
             f"成片 {info['duration']:.3f}s，计划 {planned:.3f}s，差 {info['duration'] - planned:+.3f}s")
    if info["width"] != int(spec.get("width") or info["width"]) or info["height"] != int(spec.get("height") or info["height"]):
        _add(warns, "warn", "size_mismatch",
             f"成片是 {info['width']}x{info['height']}，工程设定 {spec.get('width')}x{spec.get('height')}")
    if abs(info["fps"] - float(spec.get("fps") or info["fps"])) > 0.5:
        _add(warns, "warn", "fps_mismatch", f"成片 {info['fps']}fps，工程设定 {spec.get('fps')}fps")

    ad = probe_audio_duration(out_path)
    if mode != "mute" and project.get("source", {}).get("has_audio") and ad < 0.5:
        _add(errors, "error", "audio_missing", "成片没有音轨，但工程要求保留声音")
    if ad > 0.1 and abs(ad - info["duration"]) > 0.2:
        _add(warns, "warn", "av_drift",
             f"音轨 {ad:.3f}s、画面 {info['duration']:.3f}s，差 {ad - info['duration']:+.3f}s，结尾可能突然断音")

    # 响度与峰值：声音忽大忽小、爆音，都是这里看出来的
    lufs = vo.measure_lufs(out_path)
    if ad > 0.1 and lufs is not None:
        if not (-18.0 <= lufs <= -11.0):
            _add(warns, "warn", "loudness_off",
                 f"成片响度 {lufs:.1f} LUFS，偏离 {vo.TARGET_MIX_LUFS:.0f} 太多，手机上会明显偏小或偏炸")
        else:
            _add(infos, "info", "loudness_ok",
                 f"成片响度 {lufs:.1f} LUFS，目标 {vo.TARGET_MIX_LUFS:.0f}")
    pk = peak_dbfs(out_path)
    if ad > 0.1 and pk is not None and pk > -0.5:
        _add(warns, "warn", "peak_hot", f"峰值 {pk:.1f}dB 快贴到 0 了，有爆音风险")
    _add(infos, "info", "ok_size", f"体积 {info['size'] / 1048576:.1f}MB，{info['duration']:.2f}s")

    # 逐镜音量表：全片解一次，按镜区间取说话电平（90 分位，避开句中停顿）
    levels: dict[str, float] = {}
    if ad > 0.1:
        try:
            rows = vo.scan_levels(out_path)
            t = 0.0
            for s in sorted(project.get("shots", []), key=lambda x: int(x["id"])):
                dur = float(s.get("duration") or 0)
                seg = [v for (tt, v) in rows if t <= tt < t + dur and v > -70]
                if seg:
                    seg.sort()
                    levels[str(int(s["id"]))] = round(seg[int(len(seg) * 0.9) - 1 if len(seg) > 1 else 0], 1)
                t += dur
            if len(levels) >= 3:
                vals = sorted(levels.values())
                mid = vals[len(vals) // 2]
                quiet = {k: v for k, v in levels.items() if v < mid - 6}
                if quiet:
                    names = "、".join(f"镜{k}({v:.0f}dB)" for k, v in sorted(quiet.items(), key=lambda x: int(x[0])))
                    _add(infos, "info", "quiet_shots",
                         f"这几镜声音明显比别人小：{names}，全片中位 {mid:.0f}dB。"
                         f"换了配音的镜多半是配音录太轻（重录最省事）；没换的镜是原片这镜本身说话就轻")
        except Exception:
            pass

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warns,
        "infos": infos,
        "counts": {"error": len(errors), "warn": len(warns), "info": len(infos)},
        "duration": info["duration"],
        "planned": round(planned, 3),
        "size": info["size"],
        "shot_levels": levels,
    }
