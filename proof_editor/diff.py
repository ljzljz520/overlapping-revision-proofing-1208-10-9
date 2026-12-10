"""字级差异的函数式便捷入口（核心实现在 :mod:`proof_editor.diffing`）。"""

from __future__ import annotations

from .diffing import DiffResult, Hunk, Span, compute_diff


def diff_text(old_text: str, new_text: str,
              old_ids=None, new_ids=None) -> DiffResult:
    return compute_diff(old_text, new_text, old_ids, new_ids)


def first_effective_hunk(old_text: str, new_text: str,
                         old_ids=None, new_ids=None) -> Hunk | None:
    """返回两版之间第一处真正生效的差异块（含稳定节点 id 与位置）。"""
    return compute_diff(old_text, new_text, old_ids, new_ids).first


def first_effective_char(old_text: str, new_text: str,
                         old_ids=None, new_ids=None) -> dict | None:
    """第一处生效字的精简描述；两版一致时返回 None。"""
    h = first_effective_hunk(old_text, new_text, old_ids, new_ids)
    if h is None:
        return None
    if h.effective_side == "new" and h.new is not None:
        return {
            "char": h.new.text[0],
            "position": h.new.start,
            "node": h.new.node_ids[0],
            "tag": h.tag,
            "side": "new",
        }
    return {
        "char": h.old.text[0] if h.old else None,
        "position": h.old.start if h.old else h.effective_pos,
        "node": h.old.node_ids[0] if h.old else h.effective_node,
        "tag": h.tag,
        "side": "old",
    }


__all__ = [
    "compute_diff", "diff_text", "first_effective_hunk",
    "first_effective_char", "DiffResult", "Hunk", "Span",
]
