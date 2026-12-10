"""字级并页差异：稳定字位（节点 id）对齐 + 最长公共块。

与单纯 ``difflib`` 字符串 diff 的区别：每个字都带着引擎分配的稳定节点 id，
因此差异结论可以直接落到“哪一个字位、在哪一版的第几个显示位置、由哪次
签发首次带出”，而不是只给一串字符下标。
"""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Sequence


@dataclass(frozen=True)
class Span:
    """一段连续字符及其稳定节点 id（与 chars 逐字对齐）。"""

    start: int
    end: int
    text: str
    node_ids: tuple[int, ...]

    def __len__(self):
        return self.end - self.start


@dataclass(frozen=True)
class Hunk:
    """一处差异块。tag 取 replace / delete / insert。

    ``effective_side`` 标明“真正生效的字”落在哪一版：更正写入侧为 ``new``，
    纯删除更正为 ``old``。``effective_node`` 是该字的稳定节点 id。
    """

    tag: str
    old: Span | None
    new: Span | None
    effective_side: str
    effective_pos: int
    effective_node: int
    old_pos: int | None = None
    new_pos: int | None = None


@dataclass(frozen=True)
class DiffResult:
    old_text: str
    new_text: str
    segments: tuple[tuple[str, int, int, int, int], ...]
    hunks: tuple[Hunk, ...]
    first: Hunk | None

    @property
    def changed(self) -> bool:
        return self.first is not None

    def to_dict(self) -> dict:
        return {
            "old_text": self.old_text,
            "new_text": self.new_text,
            "changed": self.changed,
            "first_effective": None
            if self.first is None
            else {
                "tag": self.first.tag,
                "side": self.first.effective_side,
                "position": self.first.effective_pos,
                "node": self.first.effective_node,
                "char": (
                    self.first.new.text[0]
                    if self.first.effective_side == "new"
                    and self.first.new is not None
                    else self.first.old.text[0]
                    if self.first.old is not None
                    else None
                ),
                "old_pos": self.first.old_pos,
                "new_pos": self.first.new_pos,
                "old_text": self.first.old.text if self.first.old else None,
                "new_text": self.first.new.text if self.first.new else None,
            },
            "hunks": [
                {
                    "tag": h.tag,
                    "old_range": [h.old.start, h.old.end] if h.old else None,
                    "new_range": [h.new.start, h.new.end] if h.new else None,
                    "old_text": h.old.text if h.old else None,
                    "new_text": h.new.text if h.new else None,
                    "old_nodes": list(h.old.node_ids) if h.old else [],
                    "new_nodes": list(h.new.node_ids) if h.new else [],
                    "effective_side": h.effective_side,
                    "effective_position": h.effective_pos,
                    "effective_node": h.effective_node,
                }
                for h in self.hunks
            ],
        }


def _ids(ids: Sequence[int] | None, text: str) -> tuple[int, ...]:
    if ids is None:
        return tuple(range(len(text)))
    ids = tuple(ids)
    if len(ids) != len(text):
        raise ValueError(
            f"node ids length {len(ids)} does not match text length {len(text)}"
        )
    return ids


def compute_diff(
    old_text: str,
    new_text: str,
    old_ids: Sequence[int] | None = None,
    new_ids: Sequence[int] | None = None,
) -> DiffResult:
    """计算两版全文的字级差异，返回按出现顺序排列的差异块。"""
    oids = _ids(old_ids, old_text)
    nids = _ids(new_ids, new_text)

    matcher = SequenceMatcher(None, old_text, new_text, autojunk=False)
    segments: list[tuple[str, int, int, int, int]] = []
    hunks: list[Hunk] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        segments.append((tag, i1, i2, j1, j2))
        if tag == "equal":
            continue

        old_span = None
        new_span = None
        if i2 > i1:
            old_span = Span(i1, i2, old_text[i1:i2], oids[i1:i2])
        if j2 > j1:
            new_span = Span(j1, j2, new_text[j1:j2], nids[j1:j2])

        if tag == "replace":
            # 更正后的写法落在新稿侧第一字；这就是“第一处真正生效的字”。
            eff = new_span
            side = "new"
        elif tag == "insert":
            eff = new_span
            side = "new"
        else:  # delete：纯删除更正，生效点是被删的旧字
            eff = old_span
            side = "old"

        assert eff is not None
        if side == "new":
            eff_pos, eff_node = eff.start, eff.node_ids[0]
        else:
            eff_pos, eff_node = eff.start, eff.node_ids[0]

        hunks.append(
            Hunk(
                tag=tag,
                old=old_span,
                new=new_span,
                effective_side=side,
                effective_pos=eff_pos,
                effective_node=eff_node,
                old_pos=old_span.start if old_span else None,
                new_pos=new_span.start if new_span else None,
            )
        )

    return DiffResult(
        old_text=old_text,
        new_text=new_text,
        segments=tuple(segments),
        hunks=tuple(hunks),
        first=hunks[0] if hunks else None,
    )
