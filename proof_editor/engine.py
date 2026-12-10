"""墓碑式序列引擎。

节点只增不删、双链指针永久不变，删除仅置墓碑；因此：
- 节点 id 即稳定的原始字位标识，后续插入/删除不会挪动它；
- 选择性撤销只是翻转墓碑，且撤销之间互不干扰（集合语义，与撤销次序无关）；
- 任意历史状态都能按事件 seq 确定性回放得到。
"""

from .events import Insert, Delete, Undo, Redo


class Revision:
    __slots__ = ("seq", "kind", "author", "active", "nodes",
                 "target_seq", "anchor")

    def __init__(self, seq, kind, author, nodes=(), target_seq=-1, anchor=-1):
        self.seq = seq
        self.kind = kind            # "insert" | "delete" | "undo" | "redo"
        self.author = author
        self.active = True          # 该次修订当前是否生效（被撤销则 False，重做恢复 True）
        self.nodes = tuple(nodes)   # 本次插入/删除触及的节点 id
        self.target_seq = target_seq
        self.anchor = anchor        # 插入锚点（prev_node），其余类型为 -1

    def __repr__(self):
        return (f"Revision(seq={self.seq}, kind={self.kind!r}, "
                f"author={self.author!r}, active={self.active}, "
                f"nodes={self.nodes!r}, target={self.target_seq})")


class Engine:
    def __init__(self, base_text=""):
        # 并行数组，节点 id 即数组下标，永不复用
        self._char = []
        self._prev = []
        self._next = []
        self._anchor_base = []      # 原始字位：挂靠的底稿字符下标
        self._anchor_off = []       # 锚点内的补字次序
        self._birth_seq = []
        self._alive = []
        self._del_by = []           # 当前墓碑由哪条删除修订造成，无则 -1

        self.base_text = base_text
        self._head = -1
        self.revisions = {}         # seq -> Revision
        self.rev_order = []
        self._next_seq = 0

        if base_text:
            self._load_base(base_text)

    # ---------- 基础结构 ----------

    def _load_base(self, text):
        first = -1
        prev = -1
        for i, ch in enumerate(text):
            nid = len(self._char)
            self._char.append(ch)
            self._prev.append(prev)
            self._next.append(-1)
            self._anchor_base.append(i)
            self._anchor_off.append(0)
            self._birth_seq.append(-1)
            self._alive.append(True)
            self._del_by.append(-1)
            if prev == -1:
                first = nid
            else:
                self._next[prev] = nid
            prev = nid
        self._head = first

    def _new_node(self, ch, prev_node, next_node, anchor_base, anchor_off, seq):
        nid = len(self._char)
        self._char.append(ch)
        self._prev.append(prev_node)
        self._next.append(next_node)
        self._anchor_base.append(anchor_base)
        self._anchor_off.append(anchor_off)
        self._birth_seq.append(seq)
        self._alive.append(True)
        self._del_by.append(-1)
        return nid

    # ---------- 事件应用 ----------

    def apply(self, ev):
        """应用一条事件并补全其 seq，返回 seq。"""
        seq = self._next_seq
        self._next_seq += 1
        if isinstance(ev, Insert):
            self._apply_insert(ev, seq)
        elif isinstance(ev, Delete):
            self._apply_delete(ev, seq)
        elif isinstance(ev, Undo):
            self._apply_undo(ev, seq)
        elif isinstance(ev, Redo):
            self._apply_redo(ev, seq)
        else:
            raise TypeError(f"unknown event: {ev!r}")
        return seq

    def apply_many(self, events):
        return [self.apply(ev) for ev in events]

    def _apply_insert(self, ev, seq):
        if not ev.text:
            raise ValueError("empty insertion")
        anchor = ev.prev_node
        if anchor < -1 or anchor >= len(self._char):
            raise ValueError(f"insert anchor {anchor} does not exist")

        if anchor == -1:
            anchor_base, anchor_off = -1, 0
            successor = self._head
        else:
            anchor_base = self._anchor_base[anchor]
            anchor_off = self._anchor_off[anchor]
            successor = self._next[anchor]

        prev_node = anchor
        ids = []
        for ch in ev.text:
            nid = self._new_node(ch, prev_node, -1, anchor_base,
                                 anchor_off + 1 + len(ids), seq)
            if prev_node != -1:
                self._next[prev_node] = nid
            ids.append(nid)
            prev_node = nid
        # 整段插完后链尾接回原后继；anchor 即使已删也不影响，指针恒稳
        self._next[prev_node] = successor
        if successor != -1:
            self._prev[successor] = prev_node
        if anchor == -1:
            self._head = ids[0]
        else:
            self._next[anchor] = ids[0]

        self._record(Revision(seq, "insert", ev.author,
                              nodes=ids, anchor=ev.prev_node))

    def _apply_delete(self, ev, seq):
        if ev.length <= 0:
            raise ValueError("delete length must be positive")
        nid = ev.start_node
        if nid >= len(self._char) or not self._alive[nid]:
            raise ValueError(f"delete start {nid} is not a live character")
        removed = []
        nid = ev.start_node
        while len(removed) < ev.length:
            if nid == -1:
                raise ValueError("delete span runs past end of live text")
            if self._alive[nid]:
                removed.append(nid)
                self._alive[nid] = False
                self._del_by[nid] = seq
            nid = self._next[nid]
        self._record(Revision(seq, "delete", ev.author, nodes=removed))

    def _apply_undo(self, ev, seq):
        target = self.revisions.get(ev.target_seq)
        if target is None or target.kind not in ("insert", "delete"):
            raise ValueError(f"undo target {ev.target_seq} is not a content revision")
        if not target.active:
            raise ValueError(f"revision {ev.target_seq} is already undone")
        self._flip(target, make_active=False)
        target.active = False
        self._record(Revision(seq, "undo", ev.author,
                              nodes=target.nodes, target_seq=ev.target_seq))

    def _apply_redo(self, ev, seq):
        target = self.revisions.get(ev.target_seq)
        if target is None or target.kind not in ("insert", "delete"):
            raise ValueError(f"redo target {ev.target_seq} is not a content revision")
        if target.active:
            raise ValueError(f"revision {ev.target_seq} is already active")
        self._flip(target, make_active=True)
        target.active = True
        self._record(Revision(seq, "redo", ev.author,
                              nodes=target.nodes, target_seq=ev.target_seq))

    def _flip(self, target, make_active):
        """make_active 指内容修订是否生效；删除类修订的存活状态与之相反。"""
        if target.kind == "insert":
            alive = make_active
        else:
            alive = not make_active
        for nid in target.nodes:
            self._alive[nid] = alive
            # del_by 记录最近一次落到该字位的删除修订，复活后仍保留以便追溯
            if target.kind == "delete" and make_active:
                self._del_by[nid] = target.seq

    def _record(self, rev):
        self.revisions[rev.seq] = rev
        self.rev_order.append(rev.seq)

    # ---------- 视图 ----------

    def render(self):
        """终稿视图：返回当前存活文本及其节点 id（字位）序列。"""
        chars, ids = [], []
        nid = self._head
        while nid != -1:
            if self._alive[nid]:
                chars.append(self._char[nid])
                ids.append(nid)
            nid = self._next[nid]
        return "".join(chars), tuple(ids)

    def render_at(self, seq):
        """逐次修订视图：重放到第 seq 条事件（含）之后的快照状态。"""
        snap = Engine(self.base_text)
        for s in self.rev_order:
            if s > seq:
                break
            snap.apply(self._reconstruct_event(s))
        return snap

    def _reconstruct_event(self, s):
        rev = self.revisions[s]
        if rev.kind == "insert":
            return Insert(rev.author, rev.anchor,
                          "".join(self._char[n] for n in rev.nodes), seq=s)
        if rev.kind == "delete":
            return Delete(rev.author, rev.nodes[0], len(rev.nodes), seq=s)
        if rev.kind == "undo":
            return Undo(rev.author, rev.target_seq, seq=s)
        return Redo(rev.author, rev.target_seq, seq=s)

    def revision_table(self):
        """逐次修订表：按到达顺序列出每次修订及当前是否生效。"""
        rows = []
        for s in self.rev_order:
            rev = self.revisions[s]
            rows.append({
                "seq": rev.seq,
                "kind": rev.kind,
                "author": rev.author,
                "active": rev.active,
                "text": "".join(self._char[n] for n in rev.nodes),
                "nodes": rev.nodes,
                "target_seq": rev.target_seq,
            })
        return rows

    def locate(self, seq):
        """一键定位某次修订真正落在哪些字位。

        返回节点 id、每个节点的原始字位描述，以及在当前终稿中的显示位置
        （被删/被撤掉的字符显示位置为 None）。
        """
        rev = self.revisions.get(seq)
        if rev is None:
            raise KeyError(seq)
        _, live_ids = self.render()
        live_pos = {nid: i for i, nid in enumerate(live_ids)}
        out = []
        for nid in rev.nodes:
            out.append({
                "node": nid,
                "char": self._char[nid],
                "original_position": {
                    "base_index": self._anchor_base[nid],
                    "offset": self._anchor_off[nid],
                    "birth_seq": self._birth_seq[nid],
                },
                "final_position": live_pos.get(nid),
                "alive": self._alive[nid],
                "deleted_by": self._del_by[nid],
            })
        return out

    # ---------- 日志与回放 ----------

    def event_log(self):
        return [self._reconstruct_event(s) for s in self.rev_order]

    @classmethod
    def replay(cls, base_text, events):
        """确定性回放：只要事件先后顺序一致，任意中途暂停后重放结果都相同。"""
        eng = cls(base_text)
        for ev in events:
            eng.apply(ev)
        return eng
