import subprocess, sys, os, json
from pathlib import Path

sys.path.insert(0, r"D:\AI\SHUCHU DB\shotcraft")
from shotcraft import project as pj, voice as vo, check as ck, ffmpeg as ff, render as rn

root = Path(r"D:\Y 易聊\project\Y 医药陈总\shotcraft-yuan")
ffmpeg = ff.ffmpeg()

def run(*a):
    r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *a],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-600:])

def voice_at(p, sec, target, freq=440):
    run("-f", "lavfi", "-i", f"sine=f={freq}:d={sec}:sample_rate=48000",
        "-ac", "2", "-ar", "48000", str(p))
    for _ in range(4):
        cur = vo.measure_lufs(p)
        if cur is None: return
        g = target - cur
        if abs(g) < 0.8: return
        t = p.with_name(p.stem + "_t" + p.suffix)
        run("-i", str(p), "-af", f"volume={g:.2f}dB", "-ac", "2", "-ar", "48000", str(t))
        t.replace(p)

vd = vo.voice_dir(root)
voice_at(vd / "shot_002.wav", 1.7, -28.0, 330)
voice_at(vd / "shot_013.wav", 3.5, -12.0, 550)
print("配音：", {k: round(vo.measure_lufs(v), 1) for k, v in vo.collect(pj.load(root), root).items()})

p = pj.load(root)
p["spec"]["audio"]["mode"] = "mix"
pj.save(root, p)

pre = ck.precheck(pj.load(root), root)
print("自检：", pre["summary"], "| error:", [e["msg"] for e in pre["errors"]])

res = rn.render(root, root / "out" / "verify_mix.mp4", None, force=True)
print("出片：", res["ok"], round(res["duration"], 3), "s |", res["audio"]["mode"],
      "|", res["audio"]["note"], "| 增益", res["audio"].get("gains"))
print("响度：", res["audio"].get("loudness"))
print("成品自检：", res["postcheck"]["counts"])

out = root / "out" / "verify_mix.mp4"
src = root / "out" / "final.mp4"

def rms(path, st, d):
    r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-ss", f"{st}", "-t", f"{d}",
                        "-i", str(path), "-af", "astats=metadata=1:reset=0", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    import re
    v = re.findall(r"RMS level dB:\s*(-?\d+(?:\.\d+)?)", r.stderr or "")
    return max(float(x) for x in v) if v else None

print("\n镜2(配音) 4.0-5.2s :", rms(out, 4.0, 1.2))
print("镜13(配音) 22.2-24.0s:", rms(out, 22.2, 1.8))
print("镜9(原声) 17.0-18.0s :", rms(out, 17.0, 1.0))
print("镜20(原声) 37.5-38.5s:", rms(out, 37.5, 1.0))
print("对照 final(source) 17.0-18.0s:", rms(src, 17.0, 1.0))
