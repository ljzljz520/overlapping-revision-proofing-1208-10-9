"""100 段互相重叠的双作者修订：引擎 vs 黄金参考逐事件对拍。

覆盖：终稿视图、逐次修订视图、逐次修订表、一键字位定位、
事件日志确定性回放（任意前缀暂停后重放）。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.engine import Engine
from proof_editor.gold import Gold
from proof_editor.testdata import generate_suite
from tests._helpers import assert_same_state


class GoldFuzzTests(unittest.TestCase):
    def test_100_overlapping_cases(self):
        suite = generate_suite(100)
        self.assertEqual(len(suite), 100)
        for case in suite:
            with self.subTest(seed=case["seed"]):
                eng = Engine(case["base_text"])
                gold = Gold(case["base_text"])
                prefix = []
                for i, ev in enumerate(case["events"]):
                    eng.apply(ev)
                    gold.apply(ev)
                    prefix.append(ev)
                    assert_same_state(self, eng, gold)

                    # 逐次修订视图：用前缀日志重放，必须等于当前状态
                    replay = Engine.replay(case["base_text"], prefix)
                    r_text, r_ids = replay.render()
                    cur_text, cur_ids = eng.render()
                    self.assertEqual(r_text, cur_text)
                    self.assertEqual(r_ids, cur_ids)
                    self.assertEqual(replay.revision_table(),
                                     eng.revision_table())

                    # render_at 任意历史位点
                    spot = eng.render_at(ev.seq)
                    self.assertEqual(spot.render(), (cur_text, cur_ids))

                # 标准定稿
                self.assertEqual(eng.render()[0], case["expected_text"])
                self.assertEqual(eng.render()[1], case["expected_node_ids"])

                # 完整日志重放（模拟进程重开）
                reopened = Engine.replay(case["base_text"], eng.event_log())
                self.assertEqual(reopened.render(), eng.render())
                self.assertEqual(reopened.revision_table(),
                                 eng.revision_table())

    def test_render_at_matches_prefix_at_every_step(self):
        case = generate_suite(1)[0]
        eng = Engine(case["base_text"])
        for ev in case["events"]:
            eng.apply(ev)
        # 每个历史位点都与对应前缀的独立回放一致
        for s in list(eng.rev_order):
            at = eng.render_at(s)
            prefix = [e for e in case["events"] if e.seq <= s]
            ref = Engine.replay(case["base_text"], prefix)
            self.assertEqual(at.render(), ref.render())
            self.assertEqual(at.revision_table(), ref.revision_table())


if __name__ == "__main__":
    unittest.main(verbosity=2)
