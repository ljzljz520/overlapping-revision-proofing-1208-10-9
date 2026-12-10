"""一字更正跨过截止点的标准边界场景与“切碎矩阵”。

叙事固定为：底稿 ``春风又到江南岸``（错字“到”，节点 3）；更正指令
``CORR-CHAR-001`` 把“到”换成“绿”。更正的第一片在截止前到达，截止签发
``QF-2026-001`` 的标记先整条确认（旧写法留样），更正末片在截止后才到齐，
随后 ``QF-2026-002`` 合法新签独立成页（``春风又绿江南岸``）。

矩阵对每条指令随机选择分片数、随机交错分片顺序、随机字节切块与暂停续收，
断言所有跑法得到同一张确认事件表与完全相同的两份留样。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .command_stream import (
    ArchiveIngest,
    Fragment,
    fragments_to_wire,
    make_fragments,
)
from .events import Delete, Insert, event_to_dict

BASE_TEXT = "春风又到江南岸"
WRONG_CHAR = "到"
RIGHT_CHAR = "绿"
WRONG_NODE = 3          # “到”在底稿中的稳定节点 id
ANCHOR_NODE = 2         # “又”的节点 id，更正补字锚点
GREEN_NODE = 7          # 底稿 7 个字位 0..6，首个插入字“绿”分配到 7

CORRECTION_CMD = "CORR-CHAR-001"
CUTOFF_ISSUE_NO = "QF-2026-001"
NEW_ISSUE_NO = "QF-2026-002"
CUTOFF_CMD = f"ISSUE-{CUTOFF_ISSUE_NO}"
NEW_CMD = f"ISSUE-{NEW_ISSUE_NO}"
CUTOFF_ID = "CUTOFF-2026-001"

OLD_TEXT = "春风又到江南岸"
NEW_TEXT = "春风又绿江南岸"
OLD_PAGES = ("春风又到", "江南岸")
NEW_PAGES = ("春风又绿", "江南岸")
OLD_NODE_IDS = (0, 1, 2, 3, 4, 5, 6)
NEW_NODE_IDS = (0, 1, 2, GREEN_NODE, 4, 5, 6)
PAGE_SIZE = 4


def correction_envelope() -> dict:
    """一条逻辑更正指令内批量携带“删错字 + 补正字”两条修订。"""
    return {
        "cmd": "rev",
        "cid": CORRECTION_CMD,
        "events": [
            event_to_dict(Delete("editor-li", start_node=WRONG_NODE, length=1)),
            event_to_dict(Insert("editor-li", prev_node=ANCHOR_NODE, text=RIGHT_CHAR)),
        ],
    }


def cutoff_issue_envelope() -> dict:
    return {
        "cmd": "issue",
        "cid": CUTOFF_CMD,
        "issue_no": CUTOFF_ISSUE_NO,
        "signed_by": "editor-wang",
        "title": "第七期校样·截止签发",
        "cutoff": CUTOFF_ID,
        "issued_at": "2026-12-10T18:00:00+08:00",
    }


def new_issue_envelope() -> dict:
    return {
        "cmd": "issue",
        "cid": NEW_CMD,
        "issue_no": NEW_ISSUE_NO,
        "signed_by": "editor-wang",
        "title": "第七期校样·更正后补签",
        "cutoff": None,
        "issued_at": "2026-12-10T18:07:00+08:00",
    }


@dataclass(frozen=True)
class TrapSchedule:
    fragments: tuple[Fragment, ...]
    phase_a_len: int       # 截止点（I1 确认）所在前缀长度
    pieces: tuple[int, int, int]


def build_trap_schedule(seed: int = 0) -> TrapSchedule:
    """构造一个满足陷阱时序的分片到达序列。

    时序硬约束：更正首片最先到达（已开始传输）；截止签发 I1 的末片在
    更正末片之前到达（I1 先确认 = 截止点）；更正末片单独置于截止之后；
    新签发 I2 的全部分片在更正确认之后。
    """
    rng = random.Random(seed)
    kc = rng.randint(2, 6)
    k1 = rng.randint(1, 5)
    k2 = rng.randint(1, 5)

    fc = make_fragments(CORRECTION_CMD, correction_envelope(), kc)
    f1 = make_fragments(CUTOFF_CMD, cutoff_issue_envelope(), k1)
    f2 = make_fragments(NEW_CMD, new_issue_envelope(), k2)

    # 第一片固定为更正首片，保证“截止前已开始传输”
    phase_a_items: list[tuple[str, int]] = [("C", 0)]
    phase_a_items += [("C", i) for i in range(1, kc - 1)]   # 更正其余“未集齐”片
    phase_a_items += [("I1", i) for i in range(k1)]         # 截止签发全部片
    rng.shuffle(phase_a_items[1:])

    schedule: list[Fragment] = []
    for kind, i in phase_a_items:
        schedule.append(fc[i] if kind == "C" else f1[i])

    phase_a_len = len(schedule)
    schedule.append(fc[-1])          # 更正末片：过了截止点才收齐 -> 此刻才确认
    schedule.extend(f2)              # 落地后的合法新签

    return TrapSchedule(
        fragments=tuple(schedule),
        phase_a_len=phase_a_len,
        pieces=(kc, k1, k2),
    )


def run_trap(
    schedule: TrapSchedule | tuple[Fragment, ...],
    *,
    seed: int = 1,
    byte_chop: bool = True,
    pause_resume: bool = False,
    page_size: int = PAGE_SIZE,
) -> ArchiveIngest:
    """按一种投喂方式跑完陷阱场景，返回驱动后的 ingest（含档案与确认表）。"""
    fragments = schedule.fragments if isinstance(schedule, TrapSchedule) else schedule
    ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=page_size)

    if not byte_chop:
        for frag in fragments:
            ingest.feed_fragment(frag)
        if ingest.paused:
            ingest.resume()
        return ingest

    rng = random.Random(seed)
    wire = fragments_to_wire(fragments)
    pos = 0
    while pos < len(wire):
        step = rng.randint(1, 13)
        chunk = wire[pos:pos + step]
        pos += step
        if pause_resume and rng.random() < 0.12:
            ingest.pause()
        ingest.feed_bytes(chunk)
        if ingest.paused and rng.random() < 0.6:
            ingest.resume()
    if ingest.paused:
        ingest.resume()
    return ingest


def expected_signature(page_size: int = PAGE_SIZE) -> tuple:
    """标准跑法的期望指纹（直接分片、固定 3/2/2 片、不交错）。"""
    fc = make_fragments(CORRECTION_CMD, correction_envelope(), 3)
    f1 = make_fragments(CUTOFF_CMD, cutoff_issue_envelope(), 2)
    f2 = make_fragments(NEW_CMD, new_issue_envelope(), 2)
    schedule = (fc[0], fc[1], *f1, fc[2], *f2)
    ingest = run_trap(schedule, byte_chop=False, page_size=page_size)
    return ingest.reconstruction_signature()


def run_matrix(n_schedules: int = 40, seed_base: int = 20261210) -> dict:
    """跑切碎矩阵：每种随机 schedule 同时走“直接分片”和“随机字节切碎+暂停”。

    返回汇总；任何指纹偏离标准期望都会在 ``mismatches`` 中列出。
    """
    reference = expected_signature()
    mismatches: list[dict] = []
    runs = 0
    for t in range(n_schedules):
        seed = seed_base + t
        trap = build_trap_schedule(seed)

        direct = run_trap(trap, seed=seed, byte_chop=False)
        chopped = run_trap(
            trap, seed=seed + 7_000_000, byte_chop=True, pause_resume=True
        )
        runs += 2

        for label, ing in (("direct", direct), ("chopped", chopped)):
            sig = ing.reconstruction_signature()
            if sig != reference:
                mismatches.append({
                    "seed": seed,
                    "mode": label,
                    "pieces": trap.pieces,
                    "table": [(c.cmd_id, c.order, c.kind) for c in ing.table],
                    "samples": [
                        (s.issue_no, s.text, tuple(p.text for p in s.pages))
                        for s in ing.archive.samples
                    ],
                })
    return {"runs": runs, "mismatches": mismatches, "reference": reference}


def demo() -> str:
    """CLI 演示入口：跑矩阵并打印结论。"""
    report = run_matrix(n_schedules=24)
    ref_table, ref_samples = report["reference"]
    lines = [
        "边界场景：春风又到江南岸 -> 春风又绿江南岸（一字更正跨截止点）",
        f"矩阵跑次：{report['runs']}，不一致：{len(report['mismatches'])}",
        "权威确认事件表：",
    ]
    for cid, order, kind in ref_table:
        lines.append(f"  #{order} [{kind}] {cid}")
    for issue_no, text, ids, pages, _hash in ref_samples:
        lines.append(f"  留样 {issue_no}: {text}  页序={list(pages)}  节点={list(ids)}")
    if report["mismatches"]:
        lines.append("MISMATCH: " + repr(report["mismatches"][:3]))
    else:
        lines.append("PASS：半截更正未倒灌旧签；更正落地后的新签独立成页。")
    return "\n".join(lines)
