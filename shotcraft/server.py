"""本地服务：一个进程同时提供 H5 编辑器、REST API、媒体文件和渲染任务。

刻意只用 Python 标准库，克隆下来 `shotcraft serve` 就能跑，不需要 npm / 构建。
"""
from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import project as pj
from . import render as rn
from . import check as ck
from . import voice as vo

WEB = Path(__file__).resolve().parent.parent / "web"
JOBS: dict[str, dict] = {}
JOB_SEQ = {"n": 0}


def _job(kind: str) -> tuple[str, dict]:
    JOB_SEQ["n"] += 1
    jid = f"{kind}-{JOB_SEQ['n']}"
    JOBS[jid] = {"id": jid, "kind": kind, "state": "running", "done": 0, "total": 0,
                 "message": "开始", "started": time.strftime("%H:%M:%S"), "result": None}
    return jid, JOBS[jid]


def _thumb_map(root: Path, project: dict) -> dict[int, Path]:
    """首帧优先用工程自己抽的 thumbs/，没有再退回上游拆解目录。"""
    own = root / (project.get("thumbs_dir") or "thumbs")
    base = Path(project.get("imported_from") or root)
    shots_dir = base / "analysis" / "shots"
    if not shots_dir.exists():
        shots_dir = base / "shots"
    out = {}
    for s in project.get("shots", []):
        name = s.get("thumb") or ""
        for cand in ((own / f"shot_{int(s['id']):03d}.jpg"), (shots_dir / name) if name else None):
            if cand and cand.exists() and cand.stat().st_size > 2000:
                out[int(s["id"])] = cand
                break
    return out


class Handler(BaseHTTPRequestHandler):
    root: Path = Path(".")

    def log_message(self, fmt, *args):  # 安静点，别把控制台刷满
        pass

    # ---------- 基础 ----------
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _file(self, path: Path):
        if not path.exists() or not path.is_file():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix.lower() == ".mp4":
            ctype = "video/mp4"
        data = path.read_bytes()
        self._send(200, data, ctype)

    # ---------- 路由 ----------
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self._file(WEB / "index.html")
            if p.startswith("/web/"):
                return self._file(WEB / p[5:])
            if p == "/api/project":
                proj = pj.load(self.root)
                thumbs = _thumb_map(self.root, proj)
                for s in proj["shots"]:
                    s["thumb_url"] = f"/media/thumb/{s['id']}" if int(s["id"]) in thumbs else ""
                    s["still_urls"] = [f"/media/file?p={urllib.parse.quote(x)}" for x in (s.get("stills") or [])]
                proj["summary"] = pj.summary(proj)
                proj["root"] = str(self.root)
                proj["checks"] = ck.precheck(proj, self.root)
                proj["voices"] = {str(k): Path(v).name for k, v in vo.collect(proj, self.root).items()}
                proj["audio_modes"] = list(vo.AUDIO_MODES)
                return self._json(proj)
            if p == "/api/check":
                return self._json(ck.precheck(pj.load(self.root), self.root))
            if p == "/api/voices":
                got = vo.collect(pj.load(self.root), self.root)
                return self._json({"voices": {str(k): Path(v).name for k, v in got.items()}})
            if p.startswith("/api/jobs/"):
                jid = p.rsplit("/", 1)[-1]
                j = JOBS.get(jid)
                return self._json(j) if j else self._json({"error": "没有这个任务"}, 404)
            if p.startswith("/media/thumb/"):
                sid = int(p.rsplit("/", 1)[-1])
                proj = pj.load(self.root)
                thumbs = _thumb_map(self.root, proj)
                return self._file(thumbs[sid]) if sid in thumbs else self._send(404, b"", "text/plain")
            if p == "/media/file":
                q = urllib.parse.parse_qs(u.query)
                raw = (q.get("p") or [""])[0]
                target = Path(raw)
                if not target.is_absolute():
                    target = self.root / raw
                return self._file(target)
            if p.startswith("/media/preview/"):
                return self._file(self.root / "preview" / p.rsplit("/", 1)[-1])
            if p == "/api/health":
                return self._json({"ok": True, "root": str(self.root), "web": str(WEB)})
            if p == "/api/env":
                from . import deps
                return self._json(deps.doctor())
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        except Exception as e:
            return self._json({"error": str(e), "trace": traceback.format_exc()[-800:]}, 500)

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path == "/api/project":
                proj = json.loads(self._body().decode("utf-8"))
                pj.save(self.root, proj)
                return self._json({"ok": True, "saved": time.strftime("%H:%M:%S")})
            if u.path.startswith("/api/upload"):
                q = urllib.parse.parse_qs(u.query)
                name = (q.get("name") or ["upload.bin"])[0]
                safe = re.sub(r"[^\w.\-]", "_", Path(name).name) or "upload.bin"
                dest = self.root / "assets" / "user"
                dest.mkdir(parents=True, exist_ok=True)
                f = dest / safe
                f.write_bytes(self._body())
                return self._json({"ok": True, "path": str(f), "name": f.name})
            if u.path.startswith("/api/audio"):
                body = json.loads(self._body().decode("utf-8") or "{}")
                mode = body.get("mode")
                if mode not in vo.AUDIO_MODES:
                    return self._json({"error": f"mode 只能是 {vo.AUDIO_MODES}"}, 400)
                proj = pj.load(self.root)
                proj.setdefault("spec", {}).setdefault("audio", {})["mode"] = mode
                pj.save(self.root, proj)
                return self._json({"ok": True, "mode": mode})
            if u.path.startswith("/api/voice/"):
                sid = int(u.path.rsplit("/", 1)[-1])
                q = urllib.parse.parse_qs(u.query)
                name = (q.get("name") or ["voice.wav"])[0]
                ext = Path(name).suffix.lower() or ".wav"
                dest = vo.voice_dir(self.root) / f"shot_{sid:03d}{ext}"
                dest.write_bytes(self._body())
                return self._json({"ok": True, "path": str(dest), "name": dest.name})
            if u.path.startswith("/api/shots/"):
                sid = int(u.path.rsplit("/", 1)[-1])
                patch = json.loads(self._body().decode("utf-8") or "{}")
                proj = pj.load(self.root)
                s = pj.patch_shot(proj, sid, patch)
                pj.save(self.root, proj)
                return self._json({"ok": True, "shot": s})
            return self._send(404, b"", "text/plain")
        except Exception as e:
            return self._json({"error": str(e), "trace": traceback.format_exc()[-800:]}, 500)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            body = self._body()
            payload = json.loads(body.decode("utf-8")) if body.strip() else {}
            if u.path == "/api/render":
                jid, job = _job("render")
                out = payload.get("out")

                def work():
                    try:
                        def prog(d):
                            job.update(d)
                        res = rn.render(self.root, out, prog, force=bool(payload.get("force")))
                        if res.get("ok") is False:
                            job.update({"state": "blocked", "result": res, "message": "自检没过，先改问题"})
                        else:
                            job.update({"state": "done", "result": res, "done": job["total"], "message": "完成"})
                    except Exception as e:
                        job.update({"state": "error", "message": str(e)[:500],
                                    "detail": traceback.format_exc()[-1200:]})
                threading.Thread(target=work, daemon=True).start()
                return self._json({"ok": True, "job": jid})
            if u.path.startswith("/api/preview/"):
                sid = int(u.path.rsplit("/", 1)[-1])
                proj = pj.load(self.root)
                shot = pj.find_shot(proj, sid)
                job_id, job = _job("preview")

                def work():
                    try:
                        rn.render_single(proj, shot, self.root / "preview")
                        job.update({"state": "done", "message": "完成", "result": {"url": f"/media/preview/{sid}.mp4"}})
                    except Exception as e:
                        job.update({"state": "error", "message": str(e)[:400]})
                threading.Thread(target=work, daemon=True).start()
                return self._json({"ok": True, "job": job_id})
            if u.path == "/api/import":
                sub = payload.get("work")
                if not sub:
                    return self._json({"error": "缺少 work 目录"}, 400)
                proj = pj.load(self.root)
                pj.import_rea_work(proj, sub)
                pj.make_thumbs(proj, self.root)
                pj.save(self.root, proj)
                return self._json({"ok": True, "summary": pj.summary(proj)})
            return self._send(404, b"", "text/plain")
        except Exception as e:
            return self._json({"error": str(e), "trace": traceback.format_exc()[-800:]}, 500)

    do_PATCH = do_PUT

    def do_DELETE(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path.startswith("/api/voice/"):
                sid = int(u.path.rsplit("/", 1)[-1])
                killed = 0
                for ext in vo.VOICE_EXT:
                    f = vo.voice_dir(self.root) / f"shot_{sid:03d}{ext}"
                    if f.exists():
                        f.unlink()
                        killed += 1
                return self._json({"ok": True, "removed": killed})
            return self._send(404, b"", "text/plain")
        except Exception as e:
            return self._json({"error": str(e)}, 500)


def serve(root: str | Path, port: int = 8765, host: str = "127.0.0.1"):
    root = Path(root).resolve()
    if not (root / "project.json").exists():
        raise SystemExit(f"{root} 里没有 project.json，先跑 `shotcraft new <视频> --root {root}`")
    Handler.root = root
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"ShotCraft → http://{host}:{port}  (工程: {root})")
    print("Ctrl+C 退出")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        httpd.server_close()
