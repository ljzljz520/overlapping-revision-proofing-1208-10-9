"""proof_editor：墓碑式修订引擎 + 留样档案（按签发时刻回溯、并页比对）。

底层修订事件协议见 :mod:`proof_editor.events` / :mod:`proof_editor.engine`；
留样档案的新能力入口：

- :class:`~proof_editor.archive.SampleArchive`：签发号 -> 冻结刊本/页序，
  并页比对与“头一回采纳更正”追溯；
- :class:`~proof_editor.command_stream.ArchiveIngest`：分片指令重组，按整条
  指令确认时刻形成权威事件表，守住跨截止点半截更正不倒灌的边界；
- :func:`~proof_editor.diffpage.render_diff_html`：生成定位第一处生效字的差异页；
- :func:`~proof_editor.stress.run_stress`：200 万事件 / 50 留样 / 四核 / 2 秒压测。
"""

from .events import (
    Insert,
    Delete,
    Undo,
    Redo,
    event_to_dict,
    event_from_dict,
)
from .engine import Engine
from .stream import IngestStream, frame_event, split_frames
from .persistence import save_snapshot, load_snapshot

from .diffing import compute_diff, DiffResult, Hunk, Span
from .archive import (
    SampleArchive,
    RetentionArchive,
    ProofArchive,
    Archive,
    Sample,
    Page,
    IssueMarker,
    Issuance,
    SigningMark,
    EditionComparison,
    PageComparison,
    Adoption,
    paginate,
    build_archive,
    content_hash,
)
from .command_stream import (
    Fragment,
    ConfirmedCommand,
    CommandReassembler,
    ArchiveIngest,
    make_fragments,
    frame_fragment,
    fragments_to_wire,
    rebuild_from_fragments,
)
from .diffpage import render_diff_html, render_issue_html, diff_json
from .boundary import (
    BASE_TEXT as BOUNDARY_BASE_TEXT,
    OLD_TEXT as BOUNDARY_OLD_TEXT,
    NEW_TEXT as BOUNDARY_NEW_TEXT,
    CUTOFF_ISSUE_NO,
    NEW_ISSUE_NO,
    CORRECTION_CMD,
    build_trap_schedule,
    run_trap,
    run_matrix as run_boundary_matrix,
)
from .stress import run_stress, build_stress_archive, pin_cores

__all__ = [
    # 原有修订记录层
    "Insert",
    "Delete",
    "Undo",
    "Redo",
    "event_to_dict",
    "event_from_dict",
    "Engine",
    "IngestStream",
    "frame_event",
    "split_frames",
    "save_snapshot",
    "load_snapshot",
    # 差异
    "compute_diff",
    "DiffResult",
    "Hunk",
    "Span",
    # 留样档案
    "SampleArchive",
    "RetentionArchive",
    "ProofArchive",
    "Archive",
    "Sample",
    "Page",
    "IssueMarker",
    "Issuance",
    "SigningMark",
    "EditionComparison",
    "PageComparison",
    "Adoption",
    "paginate",
    "build_archive",
    "content_hash",
    # 分片确认事件表
    "Fragment",
    "ConfirmedCommand",
    "CommandReassembler",
    "ArchiveIngest",
    "make_fragments",
    "frame_fragment",
    "fragments_to_wire",
    "rebuild_from_fragments",
    # 差异页
    "render_diff_html",
    "render_issue_html",
    "diff_json",
    # 标准边界场景 / 压测
    "BOUNDARY_BASE_TEXT",
    "BOUNDARY_OLD_TEXT",
    "BOUNDARY_NEW_TEXT",
    "CUTOFF_ISSUE_NO",
    "NEW_ISSUE_NO",
    "CORRECTION_CMD",
    "build_trap_schedule",
    "run_trap",
    "run_boundary_matrix",
    "run_stress",
    "build_stress_archive",
    "pin_cores",
]
