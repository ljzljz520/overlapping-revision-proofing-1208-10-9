"""传输与持久化：乱序包大小、中途暂停、快照重开都不得改变最终状态。"""

import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.engine import Engine
from proof_editor.stream import IngestStream, frame_event
from proof_editor.persistence import save_snapshot, load_snapshot
from proof_editor.testdata import generate_suite


class StreamAndPersistenceTests(unittest.TestCase):
    def test_arbitrary_chunk_sizes_match_full_log(self):
        rng = random.Random(99)
        for case in generate_suite(20):
            with self.subTest(seed=case["seed"]):
                wire = b"".join(frame_event(ev) for ev in case["events"])
                # 每次用不同的随机切点把字节流剁碎
                stream = IngestStream(case["base_text"])
                pos = 0
                while pos < len(wire):
                    step = rng.randint(1, 7)
                    stream.feed_bytes(wire[pos:pos + step])
                    pos += step
                ref = Engine.replay(case["base_text"], case["events"])
                self.assertEqual(stream.engine.render(), ref.render())
                self.assertEqual(stream.engine.revision_table(),
                                 ref.revision_table())
                self.assertEqual(stream.applied, len(case["events"]))

    def test_one_byte_at_a_time(self):
        case = generate_suite(1)[0]
        wire = b"".join(frame_event(ev) for ev in case["events"])
        stream = IngestStream(case["base_text"])
        for byte in wire:
            stream.feed_bytes(bytes([byte]))
        ref = Engine.replay(case["base_text"], case["events"])
        self.assertEqual(stream.engine.render(), ref.render())

    def test_pause_and_resume_preserves_order_and_state(self):
        rng = random.Random(7)
        case = generate_suite(1)[0]
        wire = b"".join(frame_event(ev) for ev in case["events"])

        stream = IngestStream(case["base_text"])
        pos = 0
        checkpoint_text, checkpoint_ids = None, None
        paused = False
        while pos < len(wire):
            step = rng.randint(1, 33)
            chunk = wire[pos:pos + step]
            pos += step
            if not paused and rng.random() < 0.15:
                stream.pause()
                paused = True
                # 暂停瞬间：已应用的状态必须与对应前缀日志一致
                pre = Engine.replay(
                    case["base_text"],
                    case["events"][:stream.applied],
                )
                checkpoint_text, checkpoint_ids = pre.render()
                self.assertEqual(stream.engine.render(),
                                 (checkpoint_text, checkpoint_ids))
            stream.feed_bytes(chunk)
            if paused and stream.pending_count() > 0 and rng.random() < 0.5:
                n = stream.resume()
                self.assertGreater(n, 0)
                paused = False
        if paused:
            stream.resume()

        ref = Engine.replay(case["base_text"], case["events"])
        self.assertEqual(stream.engine.render(), ref.render())
        self.assertEqual(stream.pending_count(), 0)

    def test_snapshot_roundtrip_for_every_case(self):
        for case in generate_suite(15):
            with self.subTest(seed=case["seed"]):
                eng = Engine.replay(case["base_text"], case["events"])
                before = (eng.render(), eng.revision_table())
                with tempfile.TemporaryDirectory() as d:
                    path = os.path.join(d, f"s-{case['seed']}.json")
                    save_snapshot(eng, path, signed_by="alice")
                    reopened = load_snapshot(path)
                after_eng = reopened["engine"]
                self.assertEqual((after_eng.render(),
                                  after_eng.revision_table()), before)
                # 重开后再追加事件，seq 继续递增、不与历史冲突
                next_seq = after_eng._next_seq
                self.assertEqual(next_seq, len(case["events"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
