"""吞吐与时延（三核口径）。

指标：
- 吞吐：每秒接住 >= 10000 次短修订；
- 时延：从收尾那条修订送齐，到能读出无误终稿，P95 <= 100ms。

测量进程在 Linux 上会尽量把 CPU 亲和性收敛到 3 个核，模拟三核标准机；
亲和性设置失败（如容器受限）不影响测量本身，只在结果里注明。
"""

import os
import random
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.engine import Engine
from proof_editor.stream import IngestStream, frame_event
from proof_editor.events import Insert, Delete

N_REVISIONS = 10_000
P95_BUDGET_MS = 100.0
THROUGHPUT_TARGET = 10_000.0
LATENCY_SAMPLES = 200
BASE_LEN = 5_000


def _pin_three_cores():
    try:
        aff = sorted(os.sched_getaffinity(0))
        os.sched_setaffinity(0, aff[:3])
        return f"pinned to {sorted(os.sched_getaffinity(0))}"
    except (AttributeError, OSError) as exc:
        return f"affinity unavailable ({exc}); running on default cores"


def build_short_revisions(n, seed=42):
    """两位作者交替做单字补入/短删除，全部基于稳定节点 id 锚定。

    存活序列直接从引擎事实取，避免本地游标在长期修订后漂移。
    """
    rng = random.Random(seed)
    base = "".join("甲乙丙丁戊己庚辛壬癸"[i % 10] for i in range(BASE_LEN))
    eng = Engine(base)
    events = []
    for seq in range(n):
        author = "alice" if seq % 2 == 0 else "bob"
        live_ids = eng.render()[1]
        if rng.random() < 0.65 or len(live_ids) <= 1:
            ch = rng.choice("abcdefghijklmnopqrstuvwxyz")
            prev_node = -1 if (not live_ids or rng.random() < 0.1) \
                else live_ids[rng.randrange(len(live_ids))]
            ev = Insert(author, prev_node, ch)
            eng.apply(ev)
            events.append(ev)
        else:
            length = rng.randint(1, min(3, len(live_ids) - 1))
            at = rng.randrange(0, len(live_ids) - length + 1)
            ev = Delete(author, live_ids[at], length)
            eng.apply(ev)
            events.append(ev)
    return base, events


def percentile(sorted_values, pct):
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(sorted_values) - 1)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


class PerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.affinity_note = _pin_three_cores()
        cls.base, cls.events = build_short_revisions(N_REVISIONS)

    def test_throughput_10k_revisions_per_second(self):
        # 计时区只含引擎应用 + 收尾终稿读取
        t0 = time.perf_counter()
        eng = Engine(self.base)
        eng.apply_many(self.events)
        final_text, final_ids = eng.render()
        elapsed = time.perf_counter() - t0

        rps = N_REVISIONS / elapsed
        print(f"\n[throughput] {N_REVISIONS} revisions in {elapsed * 1000:.1f} ms "
              f"-> {rps:,.0f} rev/s ({self.affinity_note})")
        self.assertGreaterEqual(rps, THROUGHPUT_TARGET)

        # 同一日志再放一遍：确定性回放，终稿必须逐字相同
        replay = Engine.replay(self.base, self.events)
        self.assertEqual(replay.render(), (final_text, final_ids))

    def test_ingest_path_throughput_with_framing(self):
        # 把分帧/投喂整条管道也算一遍，包大小随机切碎
        rng = random.Random(123)
        wire = b"".join(frame_event(e) for e in self.events)
        stream = IngestStream(self.base)
        t0 = time.perf_counter()
        pos = 0
        while pos < len(wire):
            step = rng.randint(1, 64)
            stream.feed_bytes(wire[pos:pos + step])
            pos += step
        final_text, _ = stream.engine.render()
        elapsed = time.perf_counter() - t0
        rps = N_REVISIONS / elapsed
        print(f"[ingest+framing] {rps:,.0f} rev/s over chopped frames")
        self.assertGreaterEqual(rps, THROUGHPUT_TARGET)
        self.assertEqual(final_text, Engine.replay(
            self.base, self.events).render()[0])

    def test_tail_latency_p95_under_100ms(self):
        # 每个样本：独立文档先送齐前 99 条，再计时第 100 条（收尾修订）
        # 送齐 -> 终稿可读（render 校验无误）的耗时。
        head, tail = self.events[:99], self.events[99:100]
        samples = []
        for _ in range(LATENCY_SAMPLES):
            eng = Engine(self.base)
            eng.apply_many(head)
            t0 = time.perf_counter()
            eng.apply(tail[0])
            text, ids = eng.render()
            dt = (time.perf_counter() - t0) * 1000.0
            samples.append(dt)
            self.assertTrue(text)
            self.assertEqual(len(text), len(ids))
        samples.sort()
        p95 = percentile(samples, 0.95)
        p99 = percentile(samples, 0.99)
        print(f"\n[tail latency] P50={percentile(samples, 0.5):.3f} ms "
              f"P95={p95:.3f} ms P99={p99:.3f} ms over {LATENCY_SAMPLES} docs")
        self.assertLessEqual(p95, P95_BUDGET_MS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
