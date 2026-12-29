"""工程模型：一份 project.json 驱动全流程，H5 与对话改的是同一份数据。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import ffmpeg as ff

# 镜头动作。keep=用原片这一段；still=用一张图做推拉；clip=用一段替换视频；skip=不出画（用于删掉镜头）
ACTIONS = ("keep", "still", "clip", "skip")

DEFAULT_SUBTITLE = {"enabled": True, "size": 52, "y": 0.503, "color": "white", "border": 3}


def new_project(video: str, name: str | None = None) -> dict:
    p = Path(video).resolve()
    info = ff.probe(p)
    return {
        "version": 1,
        "name": name or p.stem,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": {**info, "path": str(p)},
        "spec": {
            "width": info["width"],
            "height": info["height"],
            "fps": info["fps"],
            "subtitle": dict(DEFAULT_SUBTITLE),
            # source=保留原声 / tts=逐镜配音 / mix=原声打底只盖改过的那几句 / mute=静音
            "audio": {"mode": "source", "path": None},
            "transition": {"type": "cut", "duration": 0.0},
        },
        "shots": [],
        "assets": {"persons": [], "scenes": []},
        "notes": "",
    }


def load(root: str | Path) -> dict:
    f = Path(root) / "project.json"
    if not f.exists():
        raise FileNotFoundError(f"工程不存在：{f}")
    return json.loads(f.read_text(encoding="utf-8"))


def save(root: str | Path, project: dict) -> None:
    f = Path(root) / "project.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(project, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def _tokens_from_filename(p: Path) -> int | None:
    m = re.search(r"shot[_-]?(\d{1,3})", p.stem, re.IGNORECASE)
    return int(m.group(1)) if m else None


def import_rea_work(project: dict, work_dir: str | Path) -> dict:
    """读 rea-video / 二创工作台的产物，把镜头表 + 首帧装进工程。

    兼容：work/analysis/shotlist.json（rea-video 原生）与 work/plan.json（工作台生成）。
    """
    work = Path(work_dir)
    analysis = work / "analysis" if (work / "analysis").exists() else work
    shots: list[dict] = []

    shotlist = analysis / "shotlist.json"
    if shotlist.exists():
        data = json.loads(shotlist.read_text(encoding="utf-8"))
        src = data.get("source", {})
        for k, key in (("duration", "duration"), ("width", "width"), ("height", "height"), ("fps", "fps")):
            if src.get(k):
                project["source"][key] = src[k]
        for s in data.get("shots", []):
            shots.append({
                "id": int(s["id"]),
                "start": round(float(s["start"]), 3),
                "end": round(float(s["end"]), 3),
                "duration": round(float(s.get("duration") or (s["end"] - s["start"])), 3),
                "action": "keep",
                "origin": s.get("origin", ""),
                "verdict": s.get("verdict", ""),
                "line": "",
                "hint": "",
                "stills": [],
                "refs": [],
                "subtitle_y": s.get("subtitle_y", DEFAULT_SUBTITLE["y"]),
                "owner": s.get("owner", ""),
            })

    plan = work / "plan.json"
    if plan.exists():
        p = json.loads(plan.read_text(encoding="utf-8"))
        if not shots:
            for s in p.get("shots", []):
                shots.append({**s, "action": "keep", "line": "", "stills": [], "refs": s.get("refs", [])})
        # 工作台 plan 里已定好的动作与素材，覆盖回来
        by_id = {int(s.get("id")): s for s in p.get("shots", []) if s.get("id")}
        for s in shots:
            src = by_id.get(s["id"])
            if not src:
                continue
            s["hint"] = src.get("hint") or s.get("hint", "")
            s["owner"] = src.get("owner") or s.get("owner", "")
            s["refs"] = src.get("refs") or []
            act = (src.get("action") or "").lower()
            if act and act != "keep":
                s["pending_action"] = src.get("action")  # 保留原意图，动作仍默认 keep，等人决定
        for key in ("natural", "voice", "style"):
            if p.get(key):
                project.setdefault("brief", {})[key] = p[key]
        for key in ("persons", "scenes"):
            if p.get(key):
                project["assets"][key] = p[key]

    # 台词：从 breakdown / cues 里按时间重叠塞进镜头
    for cue_file in (work / "out" / "cues.json", analysis / "cues.json"):
        if cue_file.exists():
            cues = json.loads(cue_file.read_text(encoding="utf-8"))
            cues = cues if isinstance(cues, list) else cues.get("cues", [])
            for c in cues:
                cs, ce = float(c.get("start") or 0), float(c.get("end") or 0)
                text = (c.get("text") or "").strip()
                if not text:
                    continue
                best, best_ov = None, 0.0
                for s in shots:
                    ov = min(ce, s["end"]) - max(cs, s["start"])
                    if ov > best_ov:
                        best, best_ov = s, ov
                if best is None:  # 句间空隙：按中点落到最近的镜
                    mid = (cs + ce) / 2
                    for s in shots:
                        if s["start"] <= mid <= s["end"]:
                            best = s
                            break
                if best is not None:
                    best["line"] = (best["line"] + " " + text).strip() if best["line"] else text

    # 首帧：每镜只取首帧（shot_XXX_first.jpg），找不到才退回 shot_XXX.jpg
    shots_dir = analysis / "shots"
    if shots_dir.exists():
        pool: dict[int, list[Path]] = {}
        for f in shots_dir.iterdir():
            if f.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                continue
            n = _tokens_from_filename(f)
            if n is not None:
                pool.setdefault(n, []).append(f)
        for s in shots:
            cands = pool.get(s["id"], [])
            first = [c for c in cands if "first" in c.stem.lower()]
            pick = first[0] if first else (cands[0] if cands else None)
            s["thumb"] = pick.name if pick else ""

    project["shots"] = sorted(shots, key=lambda x: x["id"])
    project["imported_from"] = str(work)
    return project


def make_thumbs(project: dict, root: str | Path, force: bool = False) -> int:
    """从源视频按镜起点自己抽首帧。

    不信任上游 shots 目录里的图（可能缺、可能损坏），每镜只留一张首帧，
    正好也是后面图生视频要用的那一帧。
    """
    d = Path(root) / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    made = 0
    for s in project.get("shots", []):
        f = d / f"shot_{int(s['id']):03d}.jpg"
        if f.exists() and not force and f.stat().st_size > 2000:
            s["thumb"] = f.name
            continue
        try:
            ff.run([
                "-ss", f"{float(s['start']):.3f}", "-i", project["source"]["path"],
                "-frames:v", "1", "-vf", "scale=720:-2", "-q:v", "3", str(f),
            ])
            if f.exists() and f.stat().st_size > 2000:
                s["thumb"] = f.name
                made += 1
        except Exception:
            s.setdefault("thumb", "")
    project["thumbs_dir"] = "thumbs"
    return made


def find_shot(project: dict, shot_id: int) -> dict:
    for s in project["shots"]:
        if int(s["id"]) == int(shot_id):
            return s
    raise KeyError(f"没有镜号 {shot_id}")


def patch_shot(project: dict, shot_id: int, patch: dict) -> dict:
    s = find_shot(project, shot_id)
    allowed = {
        "action", "line", "hint", "owner", "stills", "refs", "clip",
        "subtitle_y", "subtitle_size", "muted", "start", "end",
        "voice",  # 这一镜实际说的话（原片原话）。和 line 不一致就会被 check 抓出来
    }
    for k, v in patch.items():
        if k not in allowed:
            continue
        if k == "action" and v not in ACTIONS:
            raise ValueError(f"action 只能是 {ACTIONS}")
        s[k] = v
    if "start" in patch or "end" in patch:
        s["duration"] = round(float(s["end"]) - float(s["start"]), 3)
    return s


def summary(project: dict) -> dict:
    shots = project["shots"]
    total = sum(float(s["duration"]) for s in shots)
    replaced = [s for s in shots if s.get("action") in ("still", "clip")]
    return {
        "shots": len(shots),
        "total": round(total, 3),
        "replaced": len(replaced),
        "replaced_seconds": round(sum(float(s["duration"]) for s in replaced), 3),
        "kept": len([s for s in shots if s.get("action") == "keep"]),
        "skipped": len([s for s in shots if s.get("action") == "skip"]),
    }
