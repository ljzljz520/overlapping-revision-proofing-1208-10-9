"""签发传输与确认事件表的命名门面。

核心实现位于 :mod:`proof_editor.command_stream`：逻辑指令分片、按整条指令
确认时刻排序的权威事件表、以及驱动留样档案的摄取管道。
"""

from __future__ import annotations

from .command_stream import (
    ArchiveIngest,
    CommandReassembler,
    ConfirmedCommand,
    Fragment,
    fragments_to_wire,
    frame_fragment,
    make_fragments,
    rebuild_from_fragments,
)
from .archive import IssueMarker, Issuance

# 传输口径别名
IssueFragment = Fragment
CommandFragment = Fragment
FragmentAssembler = CommandReassembler
Reassembler = CommandReassembler
IssuanceIngest = ArchiveIngest
IssueStream = ArchiveIngest

# 事件表口径：确认后的指令行
EventTableRow = ConfirmedCommand
ConfirmedEvent = ConfirmedCommand


def reconstruct_archive(base_text: str, fragments, *, page_size: int = 24):
    """按分片到达次序重建档案（确定性）。"""
    return rebuild_from_fragments(base_text, fragments, page_size=page_size)


__all__ = [
    "Fragment", "IssueFragment", "CommandFragment",
    "ConfirmedCommand", "EventTableRow", "ConfirmedEvent",
    "CommandReassembler", "FragmentAssembler", "Reassembler",
    "ArchiveIngest", "IssuanceIngest", "IssueStream",
    "IssueMarker", "Issuance",
    "make_fragments", "frame_fragment", "fragments_to_wire",
    "rebuild_from_fragments", "reconstruct_archive",
]
