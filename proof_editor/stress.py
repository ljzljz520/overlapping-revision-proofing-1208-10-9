"""四核查询压测：200 万次内容事件中建立 50 份留样，捞取 + 并页定位 ≤ 2 秒。

计时区只覆盖查询路径（按签发号命中留样、相邻版本并页 diff、生成差异页并定位
第一处生效字）；200 万事件的归档构建是准备阶段，单独计时报告。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from .archive import SampleArchive, IssueMarker
from .diffpage import render_diff_html
from .events import Delete, Insert

BUDGET_SECONDS = 2.0
DEFAULT_EVENTS = 2_000_000
DEFAULT_SAMPLES = 50
NOISE_CHAR = "x"
WRONG_HEAD_CHAR = "讹"
ANCHOR_CHAR = "锚"


def pin_cores(n: int) -> dict | None:
    """把当前进程亲和性收敛到前 n 个核；容器受限则返回说明而非报错。"""
    try:
        allowed = sorted(os.sched_getaffinity(0))
        if len(allowed) >= n:
            chosen = allowed[:n]
        else:
            # 可能被更早的测试收窄过：尝试直接取前 n 个在线核
            chosen = list(range(n))
        os.sched_setaffinity(0, chosen)
        return {"requested": n, "affinity": sorted(os.sched_getaffinity(0))}
    except (AttributeError, OSError) as exc:
        return {"requested": n, "affinity": None, "error": str(exc)}


def corrected_char(i: int) -> str:
    return chr(0x4E00 + i)


def expected_sample_text(i: int, n_samples: int) -> str:
    """第 i 期签发（0 起）时，前 i+1 个字头已依次更正。"""
    fixed = "".join(corrected_char(j) for j in range(i + 1))
    remaining = WRONG_HEAD_CHAR * (n_samples - i - 1)
    return fixed + remaining + ANCHOR_CHAR


@dataclass
class StressReport:
    n_events: int
    n_samples: int
    build_seconds: float
    query_seconds: list[float]
    budget_seconds: float
    affinity: dict | None
    adjacent_checks: int
    html_bytes: int

    @property
    def min_query_seconds(self) -> float:
        return min(self.query_seconds)

    @property
    def passed(self) -> bool:
        return self.min_query_seconds <= self.budget_seconds

    def to_dict(self) -> dict:
        return {
            "n_events": self.n_events,
            "n_samples": self.n_samples,
            "build_seconds": round(self.build_seconds, 4),
            "query_seconds_rounds": [round(t, 4) for t in self.query_seconds],
            "min_query_seconds": round(self.min_query_seconds, 4),
            "budget_seconds": self.budget_seconds,
            "passed": self.passed,
            "adjacent_checks": self.adjacent_checks,
            "html_bytes": self.html_bytes,
            "affinity": self.affinity,
        }


def build_stress_archive(
    n_events: int = DEFAULT_EVENTS,
    n_samples: int = DEFAULT_SAMPLES,
    *,
    page_size: int = 32,
) -> SampleArchive:
    """构造 200 万事件 / 50 签发的档案。

    每期 40,000 个内容事件：19,999 对“插一个噪声字再删掉它”（净效果为零、
    不留活字）+ 一次单字更正（删底稿第 i 个“讹”，补正字），随后签发一期。
    事件总数恰好 n_events。
    """
    if n_events % n_samples != 0:
        raise ValueError("n_events must be divisible by n_samples")
    per_epoch = n_events // n_samples
    noise_pairs = (per_epoch - 2) // 2
    if 2 + 2 * noise_pairs != per_epoch:
        raise ValueError("per-epoch event count must be even with 2 correction events")

    base_text = WRONG_HEAD_CHAR * n_samples + ANCHOR_CHAR
    anchor_node = n_samples  # 专用噪声锚点“锚”的节点 id（底稿节点 0..n_samples）
    arch = SampleArchive(base_text=base_text, page_size=page_size)

    for i in range(n_samples):
        for _ in range(noise_pairs):
            ins = Insert("noise", prev_node=anchor_node, text=NOISE_CHAR)
            seq = arch.engine.apply(ins)
            inserted_node = arch.engine.revisions[seq].nodes[0]
            arch.engine.apply(Delete("noise", start_node=inserted_node, length=1))

        # 第 i 个字头的单字更正：先删错字位 i，再挂到前一个底稿字位后补正字
        arch.engine.apply(Delete("corrector", start_node=i, length=1))
        prev_node = i - 1 if i > 0 else -1
        arch.engine.apply(
            Insert("corrector", prev_node=prev_node, text=corrected_char(i))
        )

        arch.sign(
            IssueMarker(
                issue_no=f"QF-{i + 1:04d}",
                signed_by="stress-editor",
                title=f"压测刊第 {i + 1:02d} 期",
            )
        )

    if arch.engine._next_seq != n_events:
        raise RuntimeError(
            f"event count mismatch: {arch.engine._next_seq} != {n_events}"
        )
    if len(arch.samples) != n_samples:
        raise RuntimeError("sample count mismatch")
    return arch


def query_workload(arch: SampleArchive, *, render_pages: bool = True) -> tuple[float, int, int]:
    """计时查询区：50 份留样全部捞出 + 49 组相邻并页 diff + 首字定位 + 差异页。"""
    n = len(arch.samples)
    t0 = time.perf_counter()

    fetched = [arch.get(f"QF-{i + 1:04d}") for i in range(n)]
    if len(fetched) != n:
        raise RuntimeError("not all samples fetched")

    html_bytes = 0
    for k in range(n - 1):
        comp = arch.compare(f"QF-{k + 1:04d}", f"QF-{k + 2:04d}")
        first = comp.first_effective
        if first is None or first.effective_pos != k + 1:
            raise RuntimeError(
                f"adjacent pair {k} first effective mismatch: {first!r}"
            )
        if first.new is None or first.new.text[0] != corrected_char(k + 1):
            raise RuntimeError(f"adjacent pair {k} corrected char mismatch")
        if render_pages:
            html_bytes += len(render_diff_html(comp).encode("utf-8"))

    elapsed = time.perf_counter() - t0
    return elapsed, n - 1, html_bytes


def run_stress(
    n_events: int = DEFAULT_EVENTS,
    n_samples: int = DEFAULT_SAMPLES,
    *,
    cores: int = 4,
    rounds: int = 3,
    pin: bool = True,
) -> StressReport:
    affinity = pin_cores(cores) if pin else None

    t0 = time.perf_counter()
    arch = build_stress_archive(n_events, n_samples)
    build_seconds = time.perf_counter() - t0

    # 先做一次正确性抽查：每份留样全文都必须等于公式预期
    for i, sample in enumerate(arch.samples):
        if sample.text != expected_sample_text(i, n_samples):
            raise RuntimeError(
                f"sample {sample.issue_no} text mismatch: "
                f"{sample.text!r} != {expected_sample_text(i, n_samples)!r}"
            )

    timings: list[float] = []
    checks = 0
    html_bytes = 0
    for _ in range(rounds):
        dt, checks, html_bytes = query_workload(arch)
        timings.append(dt)

    return StressReport(
        n_events=n_events,
        n_samples=n_samples,
        build_seconds=build_seconds,
        query_seconds=timings,
        budget_seconds=BUDGET_SECONDS,
        affinity=affinity,
        adjacent_checks=checks,
        html_bytes=html_bytes,
    )
