"""留样档案：按签发号冻结每一版签出去的刊本（全文 + 页序 + 字位）。

设计要点
--------
- 一次签发（IssueMarker）在“签发标记整条指令确认”的那一刻，把引擎当前存活
  全文、稳定节点 id 序列与分页结果整体冻成一个不可变 :class:`Sample`；
- 检索以签发号为键做 O(1) 索引，200 万事件的事件表再长，捞 50 份留样也只是
  字典命中 + 取回已冻页，不做全量回放；
- 档案只认“整条指令确认后”的状态：传输中残缺的更正由 command_stream 在更
  下层挡住，永远到不了这里，因此半截更正不可能倒灌旧签本；
- 每次签发独立成页、独立存储；后续版本与历史留样并页比对，并用稳定节点 id
  定位第一处真正生效的字。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .diffing import DiffResult, Hunk, compute_diff
from .events import event_from_dict, event_to_dict
from .engine import Engine

ARCHIVE_VERSION = 1
DEFAULT_PAGE_CHARS = 24


# ---------------------------------------------------------------------------
# 数据记录
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """一页刊本：页序从 0 起，字符与节点 id 逐字对齐。"""

    index: int
    start: int           # 在该版全文中的全局字符起点
    end: int             # 全局字符终点（不含）
    text: str
    node_ids: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "node_ids": list(self.node_ids),
        }


@dataclass(frozen=True)
class IssueMarker:
    """签发标记（本身也是一条可分片传输的逻辑指令）。"""

    issue_no: str
    signed_by: str = ""
    title: str = ""
    cutoff: str | None = None     # 所属截止点标识，如 CUTOFF-2026-001
    issued_at: str | None = None  # 业务时间戳（仅展示用；权威次序看确认序号）

    def to_dict(self) -> dict[str, Any]:
        return {
            "cmd": "issue",
            "issue_no": self.issue_no,
            "signed_by": self.signed_by,
            "title": self.title,
            "cutoff": self.cutoff,
            "issued_at": self.issued_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "IssueMarker":
        return cls(
            issue_no=d["issue_no"],
            signed_by=d.get("signed_by", ""),
            title=d.get("title", ""),
            cutoff=d.get("cutoff"),
            issued_at=d.get("issued_at"),
        )


# 别名：不同口径里对“签发/留样”的叫法
Issuance = IssueMarker
SigningMark = IssueMarker


@dataclass(frozen=True)
class Sample:
    """一份留样：某次签发时刻签出去的完整刊本，永久冻结。"""

    issue_no: str
    signed_by: str
    title: str
    order: int                # 档案内签发次序（0 起）
    table_seq: int            # 在“确认时刻事件表”中的统一序号（签发指令位）
    content_seq: int          # 签发时引擎已应用的内容事件数边界
    arrival: int              # 签发标记末片到达的时序位置（确认时刻）
    text: str
    node_ids: tuple[int, ...]
    pages: tuple[Page, ...]
    page_size: int
    content_hash: str
    cutoff: str | None
    issued_at: str | None

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page_texts(self) -> tuple[str, ...]:
        return tuple(p.text for p in self.pages)

    def position_of_node(self, node_id: int) -> int | None:
        try:
            return self.node_ids.index(node_id)
        except ValueError:
            return None

    def page_of_position(self, pos: int) -> int:
        for p in self.pages:
            if p.start <= pos < p.end:
                return p.index
        return self.pages[-1].index if self.pages else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_no": self.issue_no,
            "signed_by": self.signed_by,
            "title": self.title,
            "order": self.order,
            "table_seq": self.table_seq,
            "content_seq": self.content_seq,
            "arrival": self.arrival,
            "text": self.text,
            "node_ids": list(self.node_ids),
            "pages": [p.to_dict() for p in self.pages],
            "page_size": self.page_size,
            "content_hash": self.content_hash,
            "cutoff": self.cutoff,
            "issued_at": self.issued_at,
        }


@dataclass(frozen=True)
class PageComparison:
    index: int
    old_page: Page | None
    new_page: Page | None
    diff: DiffResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "old_page": self.old_page.to_dict() if self.old_page else None,
            "new_page": self.new_page.to_dict() if self.new_page else None,
            "diff": self.diff.to_dict(),
        }


@dataclass(frozen=True)
class EditionComparison:
    """两份留样的并页比对结果。"""

    old: Sample
    new: Sample
    diff: DiffResult
    pages: tuple[PageComparison, ...]

    @property
    def first_effective(self) -> Hunk | None:
        return self.diff.first

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_issue": self.old.issue_no,
            "new_issue": self.new.issue_no,
            "diff": self.diff.to_dict(),
            "pages": [p.to_dict() for p in self.pages],
        }


@dataclass(frozen=True)
class Adoption:
    """“更正后的写法头一回被哪次签发采纳”的结论。"""

    issue_no: str
    sample: Sample
    previous_issue_no: str | None
    comparison: EditionComparison | None
    first_effective: Hunk | None
    matched_by: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "adopted_by": self.issue_no,
            "matched_by": self.matched_by,
            "previous_issue": self.previous_issue_no,
            "first_effective": None
            if self.first_effective is None
            else {
                "tag": self.first_effective.tag,
                "side": self.first_effective.effective_side,
                "position": self.first_effective.effective_pos,
                "node": self.first_effective.effective_node,
                "old_text": self.first_effective.old.text if self.first_effective.old else None,
                "new_text": self.first_effective.new.text if self.first_effective.new else None,
            },
            "comparison": self.comparison.to_dict() if self.comparison else None,
        }


# ---------------------------------------------------------------------------
# 分页
# ---------------------------------------------------------------------------


def paginate(
    text: str,
    node_ids: Sequence[int],
    page_size: int = DEFAULT_PAGE_CHARS,
) -> tuple[Page, ...]:
    """按每页 ``page_size`` 个字切页；空文档也保留一个空首页。"""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    node_ids = tuple(node_ids)
    if len(node_ids) != len(text):
        raise ValueError("node ids length must match text length")
    if not text:
        return (Page(0, 0, 0, "", ()),)

    pages: list[Page] = []
    for start in range(0, len(text), page_size):
        end = min(start + page_size, len(text))
        pages.append(
            Page(
                index=len(pages),
                start=start,
                end=end,
                text=text[start:end],
                node_ids=node_ids[start:end],
            )
        )
    return tuple(pages)


def content_hash(base_text: str, text: str) -> str:
    return hashlib.sha256(
        ("proof-editor-archive\0" + base_text + "\0" + text).encode("utf-8")
    ).hexdigest()


# ---------------------------------------------------------------------------
# 档案
# ---------------------------------------------------------------------------


class SampleArchive:
    """留样档案：驱动引擎累积修订，并在每次签发时冻结一份留样。"""

    def __init__(self, base_text: str = "", page_size: int = DEFAULT_PAGE_CHARS):
        self.base_text = base_text
        self.page_size = page_size
        self.engine = Engine(base_text)
        self.samples: list[Sample] = []
        self._by_no: dict[str, Sample] = {}
        self.cutoffs: dict[str, int] = {}

    # ---- 签发 / 检索 -----------------------------------------------------

    def sign(
        self,
        marker: IssueMarker | str,
        *,
        table_seq: int | None = None,
        arrival: int = -1,
    ) -> Sample:
        """在当前引擎状态上执行一次签发，冻出一份留样。"""
        if isinstance(marker, str):
            marker = IssueMarker(issue_no=marker)
        if marker.issue_no in self._by_no:
            raise ValueError(f"duplicate issuance number: {marker.issue_no!r}")

        text, ids = self.engine.render()
        pages = paginate(text, ids, self.page_size)
        sample = Sample(
            issue_no=marker.issue_no,
            signed_by=marker.signed_by,
            title=marker.title,
            order=len(self.samples),
            table_seq=len(self.samples) if table_seq is None else table_seq,
            content_seq=self.engine._next_seq,
            arrival=arrival,
            text=text,
            node_ids=tuple(ids),
            pages=pages,
            page_size=self.page_size,
            content_hash=content_hash(self.base_text, text),
            cutoff=marker.cutoff,
            issued_at=marker.issued_at,
        )
        self.samples.append(sample)
        self._by_no[marker.issue_no] = sample
        return sample

    # 直观别名
    issue = sign
    retain = sign

    def get(self, issue_no: str) -> Sample:
        try:
            return self._by_no[issue_no]
        except KeyError:
            raise KeyError(f"unknown issuance number: {issue_no!r}") from None

    # 别名：Retrieval 口径
    fetch_sample = get
    lookup = get
    __getitem__ = get

    def resolve(self, issue: Sample | str) -> Sample:
        return issue if isinstance(issue, Sample) else self.get(issue)

    def issue_numbers(self) -> list[str]:
        return [s.issue_no for s in self.samples]

    def __len__(self) -> int:
        return len(self.samples)

    def __contains__(self, issue_no: object) -> bool:
        return issue_no in self._by_no

    def __iter__(self) -> Iterable[Sample]:
        return iter(self.samples)

    # ---- 比对 / 采纳追溯 -------------------------------------------------

    def compare(self, old: Sample | str, new: Sample | str) -> EditionComparison:
        """把两版留样并页比对，返回字级差异与每页差异。"""
        a = self.resolve(old)
        b = self.resolve(new)
        diff = compute_diff(a.text, b.text, a.node_ids, b.node_ids)

        old_pages = {p.index: p for p in a.pages}
        new_pages = {p.index: p for p in b.pages}
        page_cmps: list[PageComparison] = []
        for idx in range(max(len(a.pages), len(b.pages))):
            op = old_pages.get(idx)
            np = new_pages.get(idx)
            page_diff = compute_diff(
                op.text if op else "",
                np.text if np else "",
                op.node_ids if op else None,
                np.node_ids if np else None,
            )
            page_cmps.append(PageComparison(idx, op, np, page_diff))

        return EditionComparison(old=a, new=b, diff=diff, pages=tuple(page_cmps))

    def compare_adjacent(self, index: int) -> EditionComparison:
        if not 0 <= index + 1 < len(self.samples):
            raise IndexError("adjacent sample pair out of range")
        return self.compare(self.samples[index], self.samples[index + 1])

    def first_adoption(
        self,
        corrected_text: str | None = None,
        *,
        node_id: int | None = None,
        of_issue: str | None = None,
    ) -> Adoption:
        """按签发先后扫描，找头一回采纳更正写法的签发。

        可按“更正后的字符串”或“更正后新字位 node id”判定；``of_issue`` 可把
        扫描起点限定在某份留样之后（不含该份）。
        """
        if corrected_text is None and node_id is None:
            raise ValueError("provide corrected_text or node_id")

        start = 0
        if of_issue is not None:
            base = self.get(of_issue)
            start = base.order + 1

        matched_by: str | None = None
        hit: Sample | None = None
        for s in self.samples[start:]:
            if corrected_text is not None and corrected_text in s.text:
                matched_by = "text"
                hit = s
                break
            if node_id is not None and node_id in s.node_ids:
                matched_by = "node"
                hit = s
                break

        if hit is None:
            raise LookupError(
                "no signed sample adopts the correction "
                f"(text={corrected_text!r}, node={node_id!r})"
            )

        prev = self.samples[hit.order - 1] if hit.order > 0 else None
        cmp = self.compare(prev, hit) if prev is not None else None
        return Adoption(
            issue_no=hit.issue_no,
            sample=hit,
            previous_issue_no=prev.issue_no if prev else None,
            comparison=cmp,
            first_effective=cmp.first_effective if cmp else (
                compute_diff("", hit.text, None, hit.node_ids).first
            ),
            matched_by=matched_by or "unknown",
        )

    def adoption_for_command(
        self,
        command_order: int,
        *,
        introduced_nodes: Sequence[int] = (),
        corrected_text: str | None = None,
    ) -> Adoption:
        """按确认事件表中的指令序号定位其后第一份合法签发。

        命令在确认表中的序号为 ``command_order``；签发指令也是表中一项，
        因此第一份 ``table_seq > command_order`` 的留样就是该指令落地之后的
        首个合法新签。再用文本/字位校验它确实带上了更正。
        """
        later = [s for s in self.samples if s.table_seq > command_order]
        if not later:
            raise LookupError(
                f"no issuance exists after confirmed command order {command_order}"
            )
        hit = min(later, key=lambda s: s.table_seq)

        if corrected_text is not None and corrected_text not in hit.text:
            raise RuntimeError(
                f"sample {hit.issue_no} after command {command_order} "
                f"does not contain corrected text {corrected_text!r}"
            )
        for nid in introduced_nodes:
            if nid not in hit.node_ids:
                raise RuntimeError(
                    f"sample {hit.issue_no} misses introduced node {nid}"
                )

        prev = self.samples[hit.order - 1] if hit.order > 0 else None
        cmp = self.compare(prev, hit) if prev is not None else None
        return Adoption(
            issue_no=hit.issue_no,
            sample=hit,
            previous_issue_no=prev.issue_no if prev else None,
            comparison=cmp,
            first_effective=cmp.first_effective if cmp else None,
            matched_by="confirmation-order",
        )

    # ---- 审计校验 / 持久化 ----------------------------------------------

    def verify_samples(self) -> list[dict[str, Any]]:
        """用完整事件日志逐边界回放，校验每份留样与当时状态逐字一致。

        签发边界 ``content_seq`` 是“签发时已应用的内容事件数”，因此边界 0
        （首条签发早于任何内容事件，典型即截止签发）也必须在校验范围内。
        """
        events = self.engine.event_log()
        at_boundary: dict[int, list[Sample]] = {}
        for s in self.samples:
            at_boundary.setdefault(s.content_seq, []).append(s)

        replay = Engine(self.base_text)
        report: list[dict[str, Any]] = []

        def check_due(applied: int) -> None:
            for s in at_boundary.get(applied, ()):  # 同一边界可能有多份签发
                text, ids = replay.render()
                ok = (
                    text == s.text
                    and tuple(ids) == s.node_ids
                    and content_hash(self.base_text, text) == s.content_hash
                )
                report.append({"issue_no": s.issue_no, "ok": ok})
                if not ok:
                    raise RuntimeError(f"sample verification failed: {s.issue_no}")

        check_due(0)
        for ev in events:
            replay.apply(ev)
            check_due(replay._next_seq)

        if len(report) != len(self.samples):
            raise RuntimeError(
                f"only verified {len(report)}/{len(self.samples)} samples; "
                "some issuance boundary is outside the event log"
            )
        return report

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": ARCHIVE_VERSION,
            "base_text": self.base_text,
            "page_size": self.page_size,
            "events": [event_to_dict(ev) for ev in self.engine.event_log()],
            "issues": [
                {
                    "marker": IssueMarker(
                        issue_no=s.issue_no,
                        signed_by=s.signed_by,
                        title=s.title,
                        cutoff=s.cutoff,
                        issued_at=s.issued_at,
                    ).to_dict(),
                    "table_seq": s.table_seq,
                    "content_seq": s.content_seq,
                    "arrival": s.arrival,
                    "content_hash": s.content_hash,
                }
                for s in self.samples
            ],
        }

    def save_json(self, path: str) -> str:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False)
        return path

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "SampleArchive":
        if doc.get("version") != ARCHIVE_VERSION:
            raise ValueError(f"unsupported archive version: {doc.get('version')!r}")
        arch = cls(doc["base_text"], page_size=doc.get("page_size", DEFAULT_PAGE_CHARS))
        issues = sorted(doc.get("issues", []), key=lambda d: (d["content_seq"], d["table_seq"]))
        ptr = 0

        def sign_due(applied: int) -> None:
            nonlocal ptr
            while ptr < len(issues) and issues[ptr]["content_seq"] == applied:
                rec = issues[ptr]
                marker = IssueMarker.from_dict(rec["marker"])
                arch.sign(
                    marker,
                    table_seq=rec.get("table_seq", len(arch.samples)),
                    arrival=rec.get("arrival", -1),
                )
                ptr += 1
            # 边界记录不应跳过：若下一份签发的边界小于当前已应用数，说明日志缺失
            if ptr < len(issues) and issues[ptr]["content_seq"] < applied:
                raise RuntimeError(
                    "issue boundary lies before replay position; event log incomplete"
                )

        sign_due(0)
        for d in doc["events"]:
            arch.engine.apply(event_from_dict(d))
            sign_due(arch.engine._next_seq)
        sign_due(len(doc["events"]))

        if ptr != len(issues) or len(arch.samples) != len(issues):
            raise RuntimeError(
                f"archive load mismatch: signed {len(arch.samples)} samples vs "
                f"{len(issues)} issue records"
            )
        arch.verify_samples()
        return arch

    @classmethod
    def load_json(cls, path: str) -> "SampleArchive":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


# 档案类型的别称，兼容不同命名习惯
RetentionArchive = SampleArchive
ProofArchive = SampleArchive
Archive = SampleArchive


def build_archive(base_text: str = "", page_size: int = DEFAULT_PAGE_CHARS) -> SampleArchive:
    return SampleArchive(base_text=base_text, page_size=page_size)
