"""留样档案的命名门面。

核心实现位于 :mod:`proof_editor.archive`；本模块把“留样 / 签发记录 / 档案”
等不同口径的常用名字集中再导出，并提供几个函数式便捷入口，方便按签发号
直接操作档案。
"""

from __future__ import annotations

from typing import Any

from .archive import (
    Adoption,
    Archive,
    EditionComparison,
    IssueMarker,
    Issuance,
    Page,
    PageComparison,
    ProofArchive,
    RetentionArchive,
    Sample,
    SampleArchive,
    build_archive,
    paginate,
)
from .diffing import compute_diff
from .diffpage import render_diff_html, render_issue_html

# 留样记录的别名：冻结的签本就是一份留样
RetainedSample = Sample
RetentionSample = Sample
IssueRecord = Sample
IssuanceRecord = Sample
SignedEdition = Sample

# 签发标记的别名
SigningMark = IssueMarker
Issue = IssueMarker


def create_retention_archive(base_text: str = "", page_size: int = 24) -> SampleArchive:
    return build_archive(base_text=base_text, page_size=page_size)


def retain_issue(archive: SampleArchive, issue_no: str, *,
                 signed_by: str = "", title: str = "",
                 cutoff: str | None = None) -> Sample:
    """登记一次签发并冻出留样。"""
    return archive.sign(
        IssueMarker(issue_no=issue_no, signed_by=signed_by, title=title, cutoff=cutoff)
    )


def retrieve_sample(archive: SampleArchive, issue_no: str) -> Sample:
    """按签发号捞出留样（O(1) 索引）。"""
    return archive.get(issue_no)


def compare_issues(archive: SampleArchive, old_issue_no: str,
                   new_issue_no: str) -> EditionComparison:
    """两份签发留样并页比对。"""
    return archive.compare(old_issue_no, new_issue_no)


def find_first_adoption(archive: SampleArchive,
                         corrected_text: str | None = None,
                         *,
                         node_id: int | None = None,
                         of_issue: str | None = None) -> Adoption:
    """查清楚更正后的写法头一回被哪次签发采纳。"""
    return archive.first_adoption(
        corrected_text, node_id=node_id, of_issue=of_issue
    )


def render_issue_diff_page(archive: SampleArchive, old_issue_no: str,
                           new_issue_no: str) -> str:
    return render_diff_html(archive.compare(old_issue_no, new_issue_no))


__all__ = [
    "SampleArchive", "RetentionArchive", "ProofArchive", "Archive",
    "Sample", "RetainedSample", "RetentionSample", "IssueRecord",
    "IssuanceRecord", "SignedEdition", "Page", "IssueMarker", "Issue",
    "Issuance", "SigningMark", "EditionComparison", "PageComparison",
    "Adoption", "paginate", "build_archive", "create_retention_archive",
    "retain_issue", "retrieve_sample", "compare_issues",
    "find_first_adoption", "render_issue_diff_page",
    "render_issue_html", "render_diff_html", "compute_diff",
]
