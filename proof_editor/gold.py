"""黄金参考实现：朴素字符表 + 每字符状态，用于与引擎逐字逐位比对。

与生产引擎刻意采用不同的数据结构（线性表扫描 vs 双链墓碑数组），
两边只通过公开事件协议通信，任何共模错误都会在对拍中暴露。
"""

from .events import Insert, Delete, Undo, Redo


class GoldChar:
    __slots__ = ("nid", "ch", "alive", "birth_seq", "del_by",
                 "anchor_base", "anchor_off")

    def __init__(self, nid, ch, birth_seq, anchor_base, anchor_off):
        self.nid = nid
        self.ch = ch
        self.alive = True
        self.birth_seq = birth_seq
        self.del_by = -1
        self.anchor_base = anchor_base
        self.anchor_off = anchor_off


class Gold:
    def __init__(self, base_text):
        self.chars = [
            GoldChar(i, ch, -1, i, 0) for i, ch in enumerate(base_text)
        ]
        self._next_id = len(self.chars)
        self._next_seq = 0
        self.revisions = {}        # seq -> dict(kind, author, active, nodes, target)
        self.order = []
        self.ins_nodes = {}

    def apply(self, ev):
        seq = self._next_seq
        self._next_seq += 1
        if isinstance(ev, Insert):
            anchor_idx = -1 if ev.prev_node == -1 else \
                next(i for i, c in enumerate(self.chars) if c.nid == ev.prev_node)
            if ev.prev_node == -1:
                anchor_base, anchor_off, insert_at = -1, 0, 0
            else:
                a = self.chars[anchor_idx]
                anchor_base, anchor_off = a.anchor_base, a.anchor_off
                insert_at = anchor_idx + 1
            ids = []
            for k, ch in enumerate(ev.text):
                gc = GoldChar(self._next_id, ch, seq,
                              anchor_base, anchor_off + 1 + k)
                self.chars.insert(insert_at, gc)
                ids.append(gc.nid)
                self._next_id += 1
                insert_at += 1
            self.ins_nodes[seq] = tuple(ids)
            self._rec(seq, "insert", ev.author, ids, -1)
        elif isinstance(ev, Delete):
            live = [c for c in self.chars if c.alive]
            start = next(i for i, c in enumerate(live) if c.nid == ev.start_node)
            ids = []
            for c in live[start:start + ev.length]:
                c.alive = False
                c.del_by = seq
                ids.append(c.nid)
            if len(ids) != ev.length:
                raise ValueError("gold: delete span too long")
            self._rec(seq, "delete", ev.author, ids, -1)
        elif isinstance(ev, Undo):
            self._toggle(ev.target_seq, False, seq, "undo", ev.author)
        elif isinstance(ev, Redo):
            self._toggle(ev.target_seq, True, seq, "redo", ev.author)
        else:
            raise TypeError(type(ev))
        return seq

    def _toggle(self, target, make_active, seq, kind, author):
        rev = self.revisions[target]
        if rev["active"] == make_active:
            raise ValueError(f"gold: revision {target} already in state {make_active}")
        # 插入类：修订生效=字符存活；删除类：修订生效=字符带墓碑
        alive = make_active if rev["kind"] == "insert" else not make_active
        for nid in rev["nodes"]:
            c = next(x for x in self.chars if x.nid == nid)
            c.alive = alive
            if rev["kind"] == "delete" and make_active:
                c.del_by = target  # 复活后仍保留最近删除修订号，便于追溯
        rev["active"] = make_active
        self._rec(seq, kind, author, rev["nodes"], target)

    def _rec(self, seq, kind, author, nodes, target):
        self.revisions[seq] = {"kind": kind, "author": author, "active": True,
                               "nodes": tuple(nodes), "target": target}
        self.order.append(seq)

    def render(self):
        live = [c for c in self.chars if c.alive]
        return "".join(c.ch for c in live), tuple(c.nid for c in live)

    def revision_table(self):
        rows = []
        for s in self.order:
            rev = self.revisions[s]
            rows.append({
                "seq": s,
                "kind": rev["kind"],
                "author": rev["author"],
                "active": rev["active"],
                "nodes": rev["nodes"],
                "target_seq": rev["target"],
            })
        return rows

    def locate(self, seq):
        rev = self.revisions[seq]
        _, live_ids = self.render()
        pos = {nid: i for i, nid in enumerate(live_ids)}
        out = []
        for c in self.chars:
            if c.nid in rev["nodes"]:
                out.append({
                    "node": c.nid,
                    "char": c.ch,
                    "original_position": {
                        "base_index": c.anchor_base,
                        "offset": c.anchor_off,
                        "birth_seq": c.birth_seq,
                    },
                    "final_position": pos.get(c.nid),
                    "alive": c.alive,
                    "deleted_by": c.del_by,
                })
        return out
