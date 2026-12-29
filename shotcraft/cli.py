"""命令行入口：shotcraft new / import / serve / render。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import ffmpeg as ff
from . import project as pj
from . import render as rn
from . import server as sv

BANNER = "ShotCraft · 本地视频二创工作台"


def cmd_new(a):
    root = Path(a.root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    proj = pj.new_project(a.video, a.name)
    if a.work:
        pj.import_rea_work(proj, a.work)
    made = pj.make_thumbs(proj, root)
    pj.save(root, proj)
    s = pj.summary(proj)
    print(f"工程已建：{root}")
    print(f"源片 {proj['source']['width']}x{proj['source']['height']} "
          f"{proj['source']['duration']:.2f}s @ {proj['source']['fps']}fps")
    print(f"镜头 {s['shots']} 个，共 {s['total']}s，抽首帧 {made} 张")


def cmd_import(a):
    root = Path(a.root).resolve()
    proj = pj.load(root)
    pj.import_rea_work(proj, a.work)
    made = pj.make_thumbs(proj, root)
    pj.save(root, proj)
    s = pj.summary(proj)
    print(f"导入完成：{s['shots']} 镜 / {s['total']}s（来自 {a.work}），抽首帧 {made} 张")


def cmd_render(a):
    root = Path(a.root).resolve()
    result = rn.render(root, a.out,
                       lambda d: print(f"  [{d.get('done')}/{d.get('total')}] {d.get('message', '')}", flush=True),
                       force=a.force)
    if not result.get("ok") and result.get("blocked"):
        blk = result["blocked"]
        print(f"自检没过（{blk['summary']}），没有出片：\n")
        for e in blk["errors"]:
            print(f"  ✗ {e['msg']}")
        for w in blk["warnings"]:
            print(f"  ! {w['msg']}")
        print("\n改完再跑，或者加 --force 强行出片。")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def cmd_check(a):
    from . import check as ck
    root = Path(a.root).resolve()
    proj = pj.load(root)
    res = ck.precheck(proj, root)
    print(f"自检：{res['summary']}\n")
    for e in res["errors"]:
        print(f"  ✗ {e['msg']}")
    for w in res["warnings"]:
        print(f"  ! {w['msg']}")
    for i in res["infos"]:
        print(f"  - {i['msg']}")
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["ok"] else 1


def cmd_probe(a):
    print(json.dumps(ff.probe(a.video), ensure_ascii=False, indent=1))


ICON = {"ok": "✓", "warn": "!", "fail": "✗", "info": "-"}


def cmd_doctor(a):
    from . import deps
    deps.activate()

    # 只有加了 --install 才会问「要不要帮你下」，且默认答案是不
    installing = getattr(a, "install", False)
    if installing:
        deps.maybe_install_ffmpeg()

    res = deps.doctor()

    print("\nShotCraft 环境体检\n")
    for c in res["checks"]:
        print(f" {ICON[c['state']]} {c['label']:<18} {c['detail']}")
        if c["state"] in ("fail", "warn") and c["fix"]:
            for line in c["fix"].splitlines():
                print(f"      → {line}")
    print()
    if res["ready"]:
        print("可以直接用了：python -m shotcraft serve --root <工程目录>")
    else:
        print("还差关键依赖。跑 python -m shotcraft doctor --install 可以让它帮你下 FFmpeg，")
        print("或者照着上面的命令自己装。")
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["ready"] else 1


def cmd_serve(a):
    from . import deps
    deps.activate()
    sv.serve(a.root, a.port, a.host)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="shotcraft", description=BANNER)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("new", help="用一条视频建工程")
    p.add_argument("video")
    p.add_argument("--root", required=True, help="工程目录")
    p.add_argument("--name", default=None)
    p.add_argument("--work", default=None, help="可选：rea-video / 工作台产物目录，直接导入镜头表")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("import", help="把 rea-video 拆解产物导入已有工程")
    p.add_argument("work")
    p.add_argument("--root", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("render", help="按 project.json 出成片")
    p.add_argument("--root", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--force", action="store_true", help="自检有错也强行出片")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("check", help="出片前自检（时间轴/字幕/素材/声音）")
    p.add_argument("--root", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("probe", help="看一条视频的参数")
    p.add_argument("video")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("doctor", help="体检：Python / FFmpeg / 字体够不够")
    p.add_argument("--install", action="store_true",
                   help="缺 FFmpeg 时问一句，同意就下到项目 .tools/bin（不改系统）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("serve", help="起本地服务（H5 编辑器）")
    p.add_argument("--root", required=True)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1")
    p.set_defaults(func=cmd_serve)

    a = ap.parse_args(argv)
    try:
        from . import deps
        deps.activate()          # 已下载的 FFmpeg 接当前进程，省得用户配 PATH
        return a.func(a) or 0
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
