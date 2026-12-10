"""四核查询压测：200 万事件中捞出 50 份留样，总用时 ≤ 2 秒。

计时区 = 50 次签发号命中 + 49 组相邻并页 diff + 第一处生效字定位 +
差异页 HTML 生成（即“点开差异页直接定位首字”的完整查询路径）。
200 万事件的档案构建在 setUpClass 中完成，不计入查询预算；构建耗时单独打印。

测量进程会尽量把亲和性收敛到 4 个核（与既有 test_4 的三核口径一致，
容器限制导致设置失败时只注明、不影响断言——查询路径本身是 O(留样数) 索引）。
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.stress import (
    BUDGET_SECONDS,
    DEFAULT_EVENTS,
    DEFAULT_SAMPLES,
    build_stress_archive,
    expected_sample_text,
    pin_cores,
    query_workload,
)


class ArchivePerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.affinity = pin_cores(4)
        t0 = time.perf_counter()
        cls.arch = build_stress_archive(DEFAULT_EVENTS, DEFAULT_SAMPLES)
        cls.build_seconds = time.perf_counter() - t0

        # 正确性底座：50 份留样全文必须与逐期更正公式一致（在 200 万事件中
        # 凭签发边界索引取回，不能靠碰巧）
        for i, sample in enumerate(cls.arch.samples):
            assert sample.text == expected_sample_text(i, DEFAULT_SAMPLES), (
                f"sample {sample.issue_no} text mismatch"
            )
        assert cls.arch.engine._next_seq == DEFAULT_EVENTS
        assert len(cls.arch.samples) == DEFAULT_SAMPLES

    def test_affinity_note(self):
        print(f"\n[archive-stress] affinity={self.affinity} "
              f"build {DEFAULT_EVENTS} events in {self.build_seconds:.2f}s")

    def test_fetch_50_samples_plus_50_diff_pages_under_2_seconds(self):
        timings = []
        html_total = 0
        checks = 0
        for round_no in range(3):
            dt, checks, html_bytes = query_workload(self.arch)
            timings.append(dt)
            html_total = html_bytes
            print(f"[archive-query] round {round_no + 1}: {dt * 1000:.1f} ms "
                  f"({checks} adjacent diffs, {html_bytes / 1024:.0f} KiB html)")

        best = min(timings)
        print(f"[archive-query] best={best * 1000:.2f} ms budget="
              f"{BUDGET_SECONDS * 1000:.0f} ms affinity={self.affinity}")
        self.assertEqual(checks, DEFAULT_SAMPLES - 1)
        self.assertGreater(html_total, 0)
        self.assertLessEqual(
            best,
            BUDGET_SECONDS,
            msg=f"50-sample retrieval + diff pages took {best:.3f}s > {BUDGET_SECONDS}s",
        )

    def test_issue_number_lookup_is_indexed(self):
        # 单独量 50 次按签发号取回（含页对象），应为亚毫秒~毫秒级
        t0 = time.perf_counter()
        for i in range(DEFAULT_SAMPLES):
            s = self.arch.get(f"QF-{i + 1:04d}")
            self.assertEqual(len(s.pages), (len(s.text) + s.page_size - 1) // s.page_size)
        elapsed = time.perf_counter() - t0
        print(f"[archive-lookup] 50 indexed fetches in {elapsed * 1000:.2f} ms")
        self.assertLess(elapsed, 0.2)

    def test_first_effective_char_each_adjacent_pair(self):
        # 每一组相邻留样只在固定字位差一个字，首字定位必须逐组精确
        from proof_editor.stress import corrected_char

        for k in range(DEFAULT_SAMPLES - 1):
            comp = self.arch.compare(f"QF-{k + 1:04d}", f"QF-{k + 2:04d}")
            first = comp.first_effective
            self.assertIsNotNone(first)
            self.assertEqual(first.effective_pos, k + 1)
            self.assertEqual(first.new.text[0], corrected_char(k + 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
