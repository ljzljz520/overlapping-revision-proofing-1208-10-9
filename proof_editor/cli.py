"""proof_editor 留样档案命令行。

子命令：
  boundary   跑一字更正跨截止点的切碎矩阵
  stress     200 万事件 / 50 留样 / 四核 / 2 秒查询压测
  demo       生成标准边界场景的档案 JSON 与差异页 HTML
  query      按签发号从档案 JSON 调出完整刊本与页序
  diff       两份签发号并页比对（文本或 HTML 差异页）
  web        启动浏览器查询界面（--demo 内置边界场景）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading

from .archive import SampleArchive
from .boundary import (
    NEW_ISSUE_NO,
    CUTOFF_ISSUE_NO,
    demo as boundary_demo,
    build_trap_schedule,
    run_trap,
)
from .diffpage import render_diff_html, render_issue_html
from .stress import run_stress


def _build_demo_archive():
    trap = build_trap_schedule(seed=0)
    ingest = run_trap(trap, seed=1, byte_chop=False)
    return ingest.archive


def cmd_boundary(args) -> int:
    from .boundary import run_matrix

    report = run_matrix(n_schedules=args.schedules)
    print(boundary_demo())
    if report["mismatches"]:
        return 1
    return 0


def cmd_stress(args) -> int:
    report = run_stress(
        n_events=args.events,
        n_samples=args.samples,
        cores=args.cores,
        rounds=args.rounds,
        pin=not args.no_pin,
    )
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if report.passed else 2


def cmd_demo(args) -> int:
    out = args.out
    os.makedirs(out, exist_ok=True)
    arch = _build_demo_archive()
    archive_path = os.path.join(out, "archive.json")
    arch.save_json(archive_path)

    old = arch.get(CUTOFF_ISSUE_NO)
    new = arch.get(NEW_ISSUE_NO)
    with open(os.path.join(out, f"{CUTOFF_ISSUE_NO}.html"), "w", encoding="utf-8") as f:
        f.write(render_issue_html(old))
    with open(os.path.join(out, f"{NEW_ISSUE_NO}.html"), "w", encoding="utf-8") as f:
        f.write(render_issue_html(new))
    comp = arch.compare(old, new)
    diff_path = os.path.join(out, f"diff_{CUTOFF_ISSUE_NO}__{NEW_ISSUE_NO}.html")
    with open(diff_path, "w", encoding="utf-8") as f:
        f.write(render_diff_html(comp))

    print(f"archive: {archive_path}")
    print(f"old issue page: {os.path.join(out, CUTOFF_ISSUE_NO + '.html')}")
    print(f"new issue page: {os.path.join(out, NEW_ISSUE_NO + '.html')}")
    print(f"diff page: {diff_path}")
    print(f"first effective: {json.dumps(comp.diff.to_dict()['first_effective'], ensure_ascii=False)}")
    return 0


def _load(args) -> SampleArchive:
    if args.archive:
        return SampleArchive.load_json(args.archive)
    raise SystemExit("query/diff 需要 --archive ARCHIVE.json（或先用 demo 生成）")


def cmd_query(args) -> int:
    arch = _load(args)
    s = arch.get(args.issue)
    print(f"签发号: {s.issue_no}")
    print(f"签发人: {s.signed_by or '-'}  题名: {s.title or '-'}")
    print(f"确认序号: {s.table_seq}  内容边界: {s.content_seq}  哈希: {s.content_hash}")
    print(f"全文({len(s.text)}字): {s.text}")
    print("页序:")
    for p in s.pages:
        print(f"  第{p.index + 1}页 [{p.start}:{p.end}] {p.text}  nodes={list(p.node_ids)}")
    if args.json:
        print(json.dumps(s.to_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_diff(args) -> int:
    arch = _load(args)
    comp = arch.compare(args.a, args.b)
    if args.html:
        with open(args.html, "w", encoding="utf-8") as f:
            f.write(render_diff_html(comp))
        print(f"diff page written: {args.html}")
    else:
        d = comp.diff.to_dict()
        print(f"{args.a} -> {args.b}")
        print(json.dumps(d["first_effective"], ensure_ascii=False, indent=2))
        for h in d["hunks"]:
            print(f"  {h['tag']}: {h['old_text']!r} -> {h['new_text']!r} "
                  f"effective node={h['effective_node']} pos={h['effective_position']}")
    return 0


def cmd_web(args) -> int:
    from .web import start_server

    if args.demo:
        arch = _build_demo_archive()
    else:
        arch = SampleArchive.load_json(args.archive)
    httpd, _thread = start_server(arch, host=args.host, port=args.port)
    actual_port = httpd.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"留样档案界面已启动: {url}  (Ctrl+C 停止)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nstopping")
        httpd.shutdown()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m proof_editor.cli",
                                description="留样档案：按签发号回溯刊本、并页比对、首字定位")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("boundary", help="一字更正跨截止点切碎矩阵")
    sp.add_argument("--schedules", type=int, default=40)
    sp.set_defaults(func=cmd_boundary)

    sp = sub.add_parser("stress", help="200 万事件/50 留样/四核/2 秒压测")
    sp.add_argument("--events", type=int, default=2_000_000)
    sp.add_argument("--samples", type=int, default=50)
    sp.add_argument("--cores", type=int, default=4)
    sp.add_argument("--rounds", type=int, default=3)
    sp.add_argument("--no-pin", action="store_true")
    sp.set_defaults(func=cmd_stress)

    sp = sub.add_parser("demo", help="生成边界场景档案与差异页")
    sp.add_argument("--out", default="sample_archive_demo")
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("query", help="按签发号调出完整刊本")
    sp.add_argument("--archive", required=True)
    sp.add_argument("--issue", required=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("diff", help="两版并页比对")
    sp.add_argument("--archive", required=True)
    sp.add_argument("--a", required=True)
    sp.add_argument("--b", required=True)
    sp.add_argument("--html", default=None)
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("web", help="启动浏览器查询界面")
    sp.add_argument("--demo", action="store_true")
    sp.add_argument("--archive", default=None)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8000)
    sp.set_defaults(func=cmd_web)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv if argv is not None else sys.argv[1:])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
