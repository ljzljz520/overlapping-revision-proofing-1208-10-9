"""底层修订事件。事件 seq 由 Engine 按到达顺序分配，顺序即权威。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Insert:
    author: str
    prev_node: int          # 插入锚点：-1 表示文首，否则为已存在节点 id（含已删节点，指针稳定）
    text: str
    seq: int = -1           # Engine 分配，外部构造时留空


@dataclass(frozen=True)
class Delete:
    author: str
    start_node: int         # 删除起点节点 id
    length: int             # 沿存活链表删除的字符数
    seq: int = -1


@dataclass(frozen=True)
class Undo:
    author: str
    target_seq: int         # 精准撤销哪一次修订
    seq: int = -1


@dataclass(frozen=True)
class Redo:
    author: str
    target_seq: int
    seq: int = -1


def event_to_dict(ev):
    if isinstance(ev, Insert):
        return {"t": "ins", "seq": ev.seq, "author": ev.author,
                "prev": ev.prev_node, "text": ev.text}
    if isinstance(ev, Delete):
        return {"t": "del", "seq": ev.seq, "author": ev.author,
                "start": ev.start_node, "length": ev.length}
    if isinstance(ev, Undo):
        return {"t": "undo", "seq": ev.seq, "author": ev.author,
                "target": ev.target_seq}
    if isinstance(ev, Redo):
        return {"t": "redo", "seq": ev.seq, "author": ev.author,
                "target": ev.target_seq}
    raise TypeError(f"unknown event type: {type(ev)!r}")


def event_from_dict(d):
    t = d["t"]
    if t == "ins":
        return Insert(author=d["author"], prev_node=d["prev"],
                      text=d["text"], seq=d["seq"])
    if t == "del":
        return Delete(author=d["author"], start_node=d["start"],
                      length=d["length"], seq=d["seq"])
    if t == "undo":
        return Undo(author=d["author"], target_seq=d["target"], seq=d["seq"])
    if t == "redo":
        return Redo(author=d["author"], target_seq=d["target"], seq=d["seq"])
    raise ValueError(f"unknown event tag: {t!r}")
