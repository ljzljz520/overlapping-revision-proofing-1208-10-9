"""测试数据生成：100 段互相重叠的双作者修订记录及标准定稿。

"重叠"指两位作者反复在同一区域内插删，事件全部基于稳定节点 id 锚定。
生成过程直接驱动黄金参考实现，并从它的真实存活序列中挑选锚点，
因此撤销/重做之后不会产生指向墓碑字符的非法事件。
"""

import random

from proof_editor.events import Insert, Delete, Undo, Redo
from proof_editor.gold import Gold

AUTHORS = ("alice", "bob")


def generate_case(seed, base_len=40, min_events=25, max_events=60):
    rng = random.Random(seed)
    base = "".join(_base_char(rng, i) for i in range(base_len))
    gold = Gold(base)
    next_id = base_len
    seq = 0
    events = []
    active_revs = {}      # seq -> (kind, nodes, active)

    n_events = rng.randint(min_events, max_events)
    while len(events) < n_events:
        choice = rng.random()
        undoable = [s for s, v in active_revs.items()
                    if v[0] in ("insert", "delete")]
        if choice < 0.18 and undoable:
            target = rng.choice(undoable)
            kind, nodes, active = active_revs[target]
            ev = Undo(rng.choice(AUTHORS), target, seq) if active \
                else Redo(rng.choice(AUTHORS), target, seq)
            gold.apply(ev)
            events.append(ev)
            active_revs[target] = (kind, nodes, not active)
            seq += 1
            continue

        live_ids = gold.render()[1]
        if choice < 0.62:  # 插入
            text = "".join(_patch_char(rng) for _ in range(rng.randint(1, 3)))
            if not live_ids or rng.random() < 0.2:
                prev_node = -1
            else:
                prev_node = live_ids[rng.randrange(len(live_ids))]
            ev = Insert(rng.choice(AUTHORS), prev_node, text, seq)
            gold.apply(ev)
            events.append(ev)
            active_revs[seq] = ("insert", gold.ins_nodes[seq], True)
            next_id += len(text)
            seq += 1
        else:  # 删除，保留至少一个字符避免空文档边界
            if len(live_ids) <= 1:
                continue
            max_len = min(4, len(live_ids) - 1)
            length = rng.randint(1, max_len)
            start_pos = rng.randrange(0, len(live_ids) - length + 1)
            ev = Delete(rng.choice(AUTHORS), live_ids[start_pos], length, seq)
            gold.apply(ev)
            events.append(ev)
            active_revs[seq] = ("delete", gold.revisions[seq]["nodes"], True)
            seq += 1

    expected_text, expected_ids = gold.render()
    return {
        "seed": seed,
        "base_text": base,
        "events": events,
        "expected_text": expected_text,
        "expected_node_ids": expected_ids,
    }


def generate_suite(n_cases=100):
    return [generate_case(seed=20260101 + i) for i in range(n_cases)]


def _base_char(rng, i):
    # 底稿用可辨识的字符，补字/删字用另一批，便于肉眼核对
    return "甲乙丙丁戊己庚辛壬癸"[i % 10]


def _patch_char(rng):
    return rng.choice("abcdefghijklmnopqrstuvwxyz")
