"""ShotCraft 自测：造一条片子，把四种声音方案各跑一遍，逐项断言。

跑法：
    python tests/selftest.py            # 默认放临时目录
    python tests/selftest.py D:\\tmp\\sc  # 指定目录

不需要网络、不需要第三方包，只要 ffmpeg。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shotcraft import check as ck          # noqa: E402
from shotcraft import ffmpeg as ff         # noqa: E402
from shotcraft import project as pj        # noqa: E402
from shotcraft import render as rn         # noqa: E402
from shotcraft import voice as vo          # noqa: E402

DUR = 12.0
SHOTS = [(1, 0.0, 4.0), (2, 4.0, 8.0), (3, 8.0, 12.0)]
PASS, FAIL = [], []


def ok(cond, name, detail=""):
    (PASS if cond else FAIL).append((name, detail))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  {detail}" if detail else ""))
    return cond


def sh(*args):
    r = subprocess.run([ff.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])


def make_source(p: Path):
    """12 秒竖屏测试片，音轨是一条正经的正弦（不是静音，能测响度）。

    不用 -shortest：那样音频尾部时间戳容易不规整，后面测 volume/atrim 会受干扰。
    """
    sh("-f", "lavfi", "-i", f"testsrc2=s=720x1280:r=30:d={DUR}",
       "-f", "lavfi", "-i", f"sine=f=220:d={DUR}:sample_rate=48000",
       "-af", "volume=-10dB", "-ac", "2", "-ar", "48000",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
       "-c:a", "aac", "-b:a", "128k", "-t", f"{DUR}", str(p))


def make_voice(p: Path, sec: float, gain_db: float, freq: float):
    """造一段配音，故意给不同音量，用来验证会不会被拉平。"""
    sh("-f", "lavfi", "-i", f"sine=f={freq}:d={sec}:sample_rate=48000",
       "-af", f"volume={gain_db}dB", "-ac", "2", "-ar", "48000", str(p))


def make_voice_at(p: Path, sec: float, target_lufs: float, freq: float = 440):
    """造一条响度精确到 target_lufs 的配音（模拟"一条用手机录、一条用 TTS"）。"""
    sh("-f", "lavfi", "-i", f"sine=f={freq}:d={sec}:sample_rate=48000",
       "-ac", "2", "-ar", "48000", str(p))
    for _ in range(4):
        cur = vo.measure_lufs(p)
        if cur is None:
            return
        g = target_lufs - cur
        if abs(g) < 0.8:
            return
        tmp = p.with_name(p.stem + "_t" + p.suffix)
        sh("-i", str(p), "-af", f"volume={g:.2f}dB", "-ac", "2", "-ar", "48000", str(tmp))
        tmp.replace(p)


def build_project(root: Path, src: Path):
    root.mkdir(parents=True, exist_ok=True)
    proj = pj.new_project(str(src), "selftest")
    proj["shots"] = [{
        "id": i, "start": a, "end": b, "duration": round(b - a, 3),
        "action": "keep", "line": f"第 {i} 句台词", "hint": "", "stills": [], "refs": [],
        "subtitle_y": 0.503, "owner": "", "voice": f"第 {i} 句台词",
    } for i, a, b in SHOTS]
    proj["spec"]["subtitle"]["mode"] = "auto"
    pj.save(root, proj)
    pj.make_thumbs(proj, root)
    pj.save(root, proj)
    return pj.load(root)


def set_mode(root: Path, mode: str):
    p = pj.load(root)
    p["spec"]["audio"]["mode"] = mode
    pj.save(root, p)


def rms_db(path: Path, start: float, dur: float) -> float | None:
    r = subprocess.run(
        [ff.ffmpeg(), "-hide_banner", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
         "-i", str(path), "-af", "astats=metadata=1:reset=0", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    import re
    vals = re.findall(r"RMS level dB:\s*(-?\d+(?:\.\d+)?)", r.stderr or "")
    return max(float(v) for v in vals) if vals else None


def main():
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="shotcraft_test_"))
    if base.exists() and any(base.iterdir()):
        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    print(f"测试目录：{base}\n")

    src = base / "src.mp4"
    print("[1] 造测试片 12s / 3 镜")
    make_source(src)
    info = ff.probe(src)
    ok(abs(info["duration"] - DUR) < 0.2, "测试片时长", f"{info['duration']:.2f}s")
    ok(info["has_audio"], "测试片有音轨")

    root = base / "proj"
    print("\n[2] 建工程")
    proj = build_project(root, src)
    ok(len(proj["shots"]) == 3, "3 个镜头")
    ok((root / "project.json").exists(), "project.json 落盘")
    thumbs = list((root / "thumbs").glob("*.jpg"))
    ok(len(thumbs) == 3, "抽了 3 张首帧", f"{len(thumbs)} 张")

    print("\n[3] 造两条音量差很大的配音（-30 LUFS / -12 LUFS，差 18dB）")
    vd = vo.voice_dir(root)
    make_voice_at(vd / "shot_001.wav", 3.5, -30.0)
    make_voice_at(vd / "shot_003.wav", 3.5, -12.0, freq=550)
    l1, l3 = vo.measure_lufs(vd / "shot_001.wav"), vo.measure_lufs(vd / "shot_003.wav")
    ok(l1 is not None and l3 is not None and abs(l1 - l3) > 12,
       "两条配音原始响度差很大", f"镜1 {l1} / 镜3 {l3} LUFS")

    print("\n[4] 出片前自检")
    pre0 = ck.precheck(pj.load(root), root)
    ok(any(w["code"] == "voice_ignored" for w in pre0["warnings"]),
       "有配音但方案是「保留原声」时会警告", pre0["summary"])
    p = pj.load(root)
    p["spec"]["audio"]["mode"] = "mix"
    pj.save(root, p)
    pre = ck.precheck(pj.load(root), root)
    ok(pre["ok"], "切到「只换改过的句子」后自检通过", pre["summary"])
    ok(any(i["code"] == "voice_gain" for i in pre["infos"]),
       "提示了会自动补多少 dB")

    results = {}
    for mode in ("source", "mute", "tts", "mix"):
        print(f"\n[5-{mode}] 出片：{mode}")
        set_mode(root, mode)
        out = root / "out" / f"{mode}.mp4"
        t0 = time.time()
        res = rn.render(root, out, None, force=True)
        cost = time.time() - t0
        results[mode] = res
        ok(res.get("ok"), f"{mode} 出片成功", f"{cost:.1f}s")
        if not res.get("ok"):
            continue
        d = res["duration"]
        ok(abs(d - DUR) < 0.08, f"{mode} 时长准确", f"{d:.3f}s / 计划 {DUR}")
        info = ff.probe(out)
        if mode == "mute":
            ok(not info["has_audio"], "静音模式确实没有音轨")
        else:
            ok(info["has_audio"], f"{mode} 有音轨")
            lufs = vo.measure_lufs(out)
            ok(lufs is not None and -18.0 <= lufs <= -11.0,
               f"{mode} 成片响度在范围内", f"{lufs} LUFS")
            pk = ck.peak_dbfs(out)
            ok(pk is None or pk <= -0.3, f"{mode} 峰值不爆", f"{pk} dB")
            ad = ck.probe_audio_duration(out)
            ok(abs(ad - d) < 0.15, f"{mode} 音轨与画面等长", f"{ad:.3f}s vs {d:.3f}s")
            post = ck.postcheck(out, {**pj.load(root)})
            ok(post["ok"], f"{mode} 成品复验通过", f"{post['counts']['error']} 错 / {post['counts']['warn']} 警")

    print("\n[6] 音量一致性（核心：两条差 28dB 的配音，出片后应该一样响）")
    for mode in ("tts", "mix"):
        out = root / "out" / f"{mode}.mp4"
        if not out.exists():
            continue
        a = rms_db(out, 1.0, 2.0)   # 镜 1（原 -34dB 的配音）
        b = rms_db(out, 9.0, 2.0)   # 镜 3（原 -6dB 的配音）
        if a is None or b is None:
            ok(False, f"{mode} 能读到两段音量")
            continue
        ok(abs(a - b) < 4.0, f"{mode} 两段配音响度已拉平", f"镜1 {a:.1f}dB / 镜3 {b:.1f}dB，差 {abs(a - b):.1f}dB")

    print("\n[7] mix 只动该动的：没配音的镜 2 应跟 source 成片完全一致")
    mix_out = root / "out" / "mix.mp4"
    src_out = root / "out" / "source.mp4"
    if mix_out.exists() and src_out.exists():
        a = rms_db(src_out, 5.0, 2.0)
        b = rms_db(mix_out, 5.0, 2.0)
        ok(a is not None and b is not None and abs(a - b) < 1.5, "镜 2 原声原样保留",
           f"source {a:.1f}dB / mix {b:.1f}dB")
        c = rms_db(mix_out, 1.0, 2.0)
        d = rms_db(mix_out, 9.0, 2.0)
        ok(c is not None and d is not None and abs(c - d) < 4.0,
           "mix 里两段配音彼此一样响", f"镜1 {c:.1f}dB / 镜3 {d:.1f}dB" if c and d else "")
        ok(c is not None and b is not None and abs(c - b) < 6.0,
           "配音段和原声段不会一高一低", f"配音 {c:.1f}dB / 原声 {b:.1f}dB" if c and b else "")

    print("\n[8] 拦截：把时间轴改出空档，应该被挡住")
    p = pj.load(root)
    p["shots"][1]["start"] = 4.5
    p["shots"][1]["duration"] = 3.5
    pj.save(root, p)
    bad = ck.precheck(pj.load(root), root)
    ok(not bad["ok"] and any(e["code"] == "timeline_gap" for e in bad["errors"]),
       "空档被拦住")
    blocked = rn.render(root, root / "out" / "blocked.mp4", None, force=False)
    ok(blocked.get("ok") is False and blocked.get("blocked"), "不 force 时拒绝出片")
    fixed = rn.render(root, root / "out" / "fixed.mp4", None, force=True)
    ok(fixed.get("ok"), "force 时仍然出片")

    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for n, d in FAIL:
            print(f"  ✗ {n}  {d}")
    print("=" * 52)
    (base / "selftest_report.json").write_text(
        json.dumps({"pass": len(PASS), "fail": len(FAIL),
                    "failed": [{"name": n, "detail": d} for n, d in FAIL],
                    "when": time.strftime("%Y-%m-%d %H:%M:%S")},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
