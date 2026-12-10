"""跨字位精准撤销。

场景：alice 的一段删除与 bob 的一段补写在同一字位区间相交，
随后 bob 在边界补字。分别按两种撤销次序（先撤删除 / 先撤补写）重放，
校订底稿必须得到完全相同的剩余文本与逐次修订表，
且任何一次单作者撤销都不得误删另一位作者的字。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.engine import Engine
from proof_editor.events import Insert, Delete, Undo, Redo
from proof_editor.persistence import save_snapshot, load_snapshot

BASE = "0123456789"


def build_events():
    # seq0 alice 删除 2345；seq1 bob 在 1 后补 xyz（落在被删区间内，产生交集）
    # seq2 bob 在边界 6 前再补 w（边界字符补齐）
    return [
        Delete("alice", start_node=2, length=4),          # 删 2,3,4,5
        Insert("bob", prev_node=1, text="xyz"),
        Insert("bob", prev_node=6, text="w"),
    ]


def undo_both_orders():
    """返回 (先撤删除, 先撤补写) 两个引擎。"""
    order_a = build_events() + [
        Undo("bob", target_seq=1),   # 先撤 bob 的补写 xyz
        Undo("alice", target_seq=0), # 再撤 alice 的删除
    ]
    order_b = build_events() + [
        Undo("alice", target_seq=0),  # 先撤 alice 的删除
        Undo("bob", target_seq=1),    # 再撤 bob 的补写
    ]
    return Engine.replay(BASE, order_a), Engine.replay(BASE, order_b)


class CrossPositionUndoTests(unittest.TestCase):
    def test_intersection_state_before_undo(self):
        eng = Engine.replay(BASE, build_events())
        text, ids = eng.render()
        # 2345 被删；xyz 插在 1 之后；w 补在 6 之前
        self.assertEqual(text, "01xyz6w789")
        loc = {r["seq"]: r for r in eng.revision_table()}
        self.assertTrue(loc[0]["active"])
        self.assertTrue(loc[1]["active"])
        self.assertTrue(loc[2]["active"])

    def test_both_undo_orders_identical_remainder(self):
        a, b = undo_both_orders()
        self.assertEqual(a.render(), b.render())
        text, _ = a.render()
        # xyz 已撤；2345 复活；边界补字 w 保留（不属于被撤的那次修订）
        self.assertEqual(text, "0123456w789")

    def test_both_undo_orders_identical_revision_table(self):
        a, b = undo_both_orders()
        ta, tb = a.revision_table(), b.revision_table()
        # 撤销事件本身的 seq/作者次序可能不同，但内容修订行必须完全一致
        content_a = [(r["seq"], r["kind"], r["author"], r["active"],
                      r["nodes"], r["target_seq"])
                     for r in ta if r["kind"] in ("insert", "delete")]
        content_b = [(r["seq"], r["kind"], r["author"], r["active"],
                      r["nodes"], r["target_seq"])
                     for r in tb if r["kind"] in ("insert", "delete")]
        self.assertEqual(content_a, content_b)
        flags = {r["seq"]: r["active"] for r in ta}
        self.assertFalse(flags[0])   # alice 删除已撤
        self.assertFalse(flags[1])   # bob 补写已撤
        self.assertTrue(flags[2])    # 边界补字未动
        # 两条撤销记录都指向正确的内容修订
        undo_targets_a = sorted(r["target_seq"] for r in ta
                                if r["kind"] == "undo")
        undo_targets_b = sorted(r["target_seq"] for r in tb
                                if r["kind"] == "undo")
        self.assertEqual(undo_targets_a, [0, 1])
        self.assertEqual(undo_targets_b, [0, 1])

    def test_undo_never_removes_other_author_chars(self):
        # 只撤 alice 的删除：bob 的 xyz 和 w 一个都不能少
        eng = Engine.replay(BASE, build_events() + [Undo("carol", target_seq=0)])
        text, _ = eng.render()
        self.assertEqual(text, "01xyz23456w789")
        self.assertIn("xyz", text)
        self.assertIn("w", text)

        # 只撤 bob 的补写：alice 删掉的 2345 不能因此复活
        eng2 = Engine.replay(BASE, build_events() + [Undo("carol", target_seq=1)])
        text2, _ = eng2.render()
        self.assertEqual(text2, "016w789")
        for ch in "2345":
            self.assertNotIn(ch, text2)

    def test_redo_restores_intersection(self):
        eng = Engine.replay(
            BASE,
            build_events() + [
                Undo("alice", target_seq=0),
                Undo("bob", target_seq=1),
                Redo("alice", target_seq=0),
                Redo("bob", target_seq=1),
            ],
        )
        # 重做后应精确回到撤销前的终稿
        self.assertEqual(eng.render()[0], "01xyz6w789")
        flags = {r["seq"]: r["active"] for r in eng.revision_table()}
        self.assertTrue(flags[0])
        self.assertTrue(flags[1])

    def test_signed_snapshot_reopens_by_author_and_original_position(self):
        eng = Engine.replay(BASE, build_events())
        signed_loc = {seq: eng.locate(seq) for seq in (0, 1, 2)}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "signed.json")
            save_snapshot(eng, path, signed_by="alice", note="签稿定位版本")
            reopened = load_snapshot(path)
        reng = reopened["engine"]
        self.assertEqual(reopened["signed_by"], "alice")
        self.assertEqual(reopened["signed_final_text"], "01xyz6w789")
        self.assertEqual(reng.render(), eng.render())
        # 重开后按作者 + 原始字位复现定位
        for seq in (0, 1, 2):
            self.assertEqual(
                [(x["node"], x["char"], x["original_position"],
                  x["final_position"], x["alive"]) for x in reng.locate(seq)],
                [(x["node"], x["char"], x["original_position"],
                  x["final_position"], x["alive"]) for x in signed_loc[seq]],
            )
        # 重开后继续叠加修订，序号不冲突、状态连续
        reng.apply(Insert("bob", prev_node=0, text="q"))
        self.assertEqual(reng.render()[0], "0q1xyz6w789")

    def test_correction_draft_both_orders_as_independent_docs(self):
        # 用同一份校订底稿分别独立建文档，模拟两次不同的反悔操作流
        baseline = Engine.replay(BASE, build_events())
        base_table = {r["seq"]: r for r in baseline.revision_table()}
        for eng in undo_both_orders():
            table = {r["seq"]: r for r in eng.revision_table()}
            # 每次修订落到的字位（稳定节点 id）与基线完全相同
            for seq in (0, 1, 2):
                self.assertEqual(table[seq]["nodes"], base_table[seq]["nodes"])
            self.assertEqual(eng.render()[0], "0123456w789")


if __name__ == "__main__":
    unittest.main(verbosity=2)
