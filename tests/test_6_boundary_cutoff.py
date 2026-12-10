"""守死跨截止点的一字更正边界。

核心不变量（无论更正指令与签发标记被切得多碎、如何交错、是否暂停续收）：

1. 权威事件表按“整条指令真正确认的时刻”排序，而非首片开始传输的时刻；
2. 截止签发先确认 -> 旧写法（“到”）完整冻成 QF-2026-001 的页序；
3. 截止前只到一半的更正绝不应用、绝不倒灌旧签；
4. 更正末片过截止后到齐才确认生效；其后的合法新签 QF-2026-002 单开独立页，
   全文为“春风又绿江南岸”。

本文件用随机切碎矩阵、逐字节投喂、暂停期间集齐、显式截止点、摘要损坏等
多种跑法交叉锁定。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.archive import SampleArchive
from proof_editor.boundary import (
    BASE_TEXT,
    CUTOFF_CMD,
    CUTOFF_ID,
    CUTOFF_ISSUE_NO,
    CORRECTION_CMD,
    NEW_CMD,
    NEW_ISSUE_NO,
    OLD_TEXT,
    NEW_TEXT,
    OLD_PAGES,
    NEW_PAGES,
    OLD_NODE_IDS,
    NEW_NODE_IDS,
    PAGE_SIZE,
    build_trap_schedule,
    expected_signature,
    run_matrix,
    run_trap,
)
from proof_editor.command_stream import (
    ArchiveIngest,
    Fragment,
    fragments_to_wire,
    make_fragments,
    rebuild_from_fragments,
)
from proof_editor.boundary import correction_envelope, cutoff_issue_envelope, new_issue_envelope


def assert_canonical_samples(testcase, ingest):
    arch = ingest.archive
    testcase.assertEqual([s.issue_no for s in arch.samples],
                          [CUTOFF_ISSUE_NO, NEW_ISSUE_NO])

    old, new = arch.samples
    # 旧签：错字“到”完整保留，页序与稳定字位原样
    testcase.assertEqual(old.text, OLD_TEXT)
    testcase.assertEqual(old.text, "春风又到江南岸")
    testcase.assertEqual(tuple(p.text for p in old.pages), OLD_PAGES)
    testcase.assertEqual(tuple(p.node_ids for p in old.pages),
                         (OLD_NODE_IDS[:4], OLD_NODE_IDS[4:]))
    testcase.assertEqual(old.node_ids, OLD_NODE_IDS)
    testcase.assertIn("到", old.text)
    testcase.assertNotIn("绿", old.text)
    testcase.assertEqual(old.cutoff, CUTOFF_ID)

    # 新签：更正后的写法，独立成页
    testcase.assertEqual(new.text, NEW_TEXT)
    testcase.assertEqual(tuple(p.text for p in new.pages), NEW_PAGES)
    testcase.assertEqual(new.node_ids, NEW_NODE_IDS)
    testcase.assertIn("绿", new.text)
    testcase.assertNotIn("到", new.text)
    testcase.assertIsNot(old, new)
    testcase.assertNotEqual(old.content_hash, new.content_hash)

    # 确认事件表次序：截止签发 -> 更正 -> 补签
    testcase.assertEqual([c.cmd_id for c in ingest.table],
                         [CUTOFF_CMD, CORRECTION_CMD, NEW_CMD])
    testcase.assertEqual([c.order for c in ingest.table], [0, 1, 2])
    testcase.assertEqual([c.kind for c in ingest.table],
                         ["issue", "rev", "issue"])

    # 更正指令的确认序号晚于截止签发，尽管它的首片最先到达
    corr = ingest.command_by_id(CORRECTION_CMD)
    cutoff = ingest.command_by_id(CUTOFF_CMD)
    testcase.assertEqual(corr.started_arrival, 0)
    testcase.assertLess(cutoff.confirmed_arrival, corr.confirmed_arrival)
    testcase.assertLess(corr.started_arrival, cutoff.confirmed_arrival)
    testcase.assertGreater(corr.order, cutoff.order)

    # 档案自带的首次采纳结论必须落在第二份签发
    adoption = arch.first_adoption(corrected_text="绿")
    testcase.assertEqual(adoption.issue_no, NEW_ISSUE_NO)
    testcase.assertEqual(adoption.first_effective.effective_node, 7)


class CanonicalBoundaryTests(unittest.TestCase):
    def test_direct_fragment_schedule_is_canonical(self):
        trap = build_trap_schedule(seed=0)
        ingest = run_trap(trap, byte_chop=False)
        assert_canonical_samples(self, ingest)

    def test_byte_chopped_wire_matches_direct(self):
        trap = build_trap_schedule(seed=17)
        direct = run_trap(trap, seed=1, byte_chop=False)
        # 把同一份分片序列编码成 wire，再一个字节一个字节喂
        ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=PAGE_SIZE)
        wire = fragments_to_wire(trap.fragments)
        for byte in wire:
            ingest.feed_bytes(bytes([byte]))
        self.assertEqual(ingest.reconstruction_signature(),
                         direct.reconstruction_signature())
        assert_canonical_samples(self, ingest)

    def test_random_byte_chunks_with_pause_resume_match(self):
        trap = build_trap_schedule(seed=23)
        ingest = run_trap(trap, seed=4242, byte_chop=True, pause_resume=True)
        self.assertEqual(ingest.reconstruction_signature(), expected_signature())
        assert_canonical_samples(self, ingest)

    def test_fragmentation_matrix_all_schedules_identical(self):
        report = run_matrix(n_schedules=30, seed_base=777)
        self.assertEqual(report["mismatches"], [],
                         msg=f"boundary mismatches: {report['mismatches'][:2]}")
        self.assertGreaterEqual(report["runs"], 60)
        # 标准指纹本身就是 canonical 两份留样
        ref_table, ref_samples = report["reference"]
        self.assertEqual([c[0] for c in ref_table],
                         [CUTOFF_CMD, CORRECTION_CMD, NEW_CMD])
        self.assertEqual([s[1] for s in ref_samples], [OLD_TEXT, NEW_TEXT])


class CutoffBarrierTests(unittest.TestCase):
    def test_half_correction_at_cutoff_never_pollutes_old_issue(self):
        trap = build_trap_schedule(seed=31)
        ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=PAGE_SIZE)

        # 投喂截止前缀：更正只到了“缺末片”的状态，截止签发已整条确认
        for frag in trap.fragments[:trap.phase_a_len]:
            ingest.feed_fragment(frag)

        cutoff_pos = ingest.mark_cutoff(CUTOFF_ID)
        self.assertEqual(cutoff_pos, trap.phase_a_len)
        self.assertEqual(ingest.archive.cutoffs[CUTOFF_ID], trap.phase_a_len)

        # 截止点时刻：只有旧签一份留样，更正尚未进确认表、引擎仍是底稿
        self.assertEqual([s.issue_no for s in ingest.archive.samples],
                         [CUTOFF_ISSUE_NO])
        self.assertEqual(ingest.archive.get(CUTOFF_ISSUE_NO).text, OLD_TEXT)
        self.assertEqual([c.cmd_id for c in ingest.table], [CUTOFF_CMD])
        self.assertEqual(ingest.reassembler.pending(CORRECTION_CMD),
                         trap.pieces[0] - 1)
        self.assertEqual(ingest.archive.engine.render()[0], BASE_TEXT)

        # 截止后补收更正末片 -> 确认并生效；再收新签发分片 -> 独立新页
        for frag in trap.fragments[trap.phase_a_len:]:
            ingest.feed_fragment(frag)

        assert_canonical_samples(self, ingest)
        # 截止屏障切在前缀长度 L 处；更正末片正是屏障后的第 L 个到达槽（索引 L）
        corr = ingest.command_by_id(CORRECTION_CMD)
        self.assertLessEqual(cutoff_pos, corr.confirmed_arrival)
        last_corr_frag = trap.fragments[trap.phase_a_len]
        self.assertEqual(last_corr_frag.cmd_id, CORRECTION_CMD)
        self.assertEqual(last_corr_frag.index, trap.pieces[0] - 1)

    def test_pause_before_confirmation_holds_everything_then_resume(self):
        trap = build_trap_schedule(seed=41)
        ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=PAGE_SIZE)
        ingest.pause()
        for frag in trap.fragments:
            ingest.feed_fragment(frag)

        # 分片全部到齐、三条指令都已确认，但应用被暂停：档案仍为空
        self.assertEqual(len(ingest.table), 3)
        self.assertEqual(ingest.pending_commands(), 3)
        self.assertEqual(len(ingest.archive.samples), 0)
        self.assertEqual(ingest.archive.engine.render()[0], BASE_TEXT)

        n = ingest.resume()
        self.assertEqual(n, 3)
        self.assertEqual(ingest.pending_commands(), 0)
        assert_canonical_samples(self, ingest)

    def test_resume_mid_stream_preserves_order(self):
        trap = build_trap_schedule(seed=53)
        ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=PAGE_SIZE)
        frags = trap.fragments
        cut = len(frags) // 2
        for frag in frags[:cut]:
            ingest.feed_fragment(frag)
        ingest.pause()
        for frag in frags[cut:]:
            ingest.feed_fragment(frag)
        ingest.resume()
        assert_canonical_samples(self, ingest)


class ReconstructionAndIntegrityTests(unittest.TestCase):
    def test_rebuild_from_recorded_fragment_log_is_deterministic(self):
        trap = build_trap_schedule(seed=61)
        sig1 = rebuild_from_fragments(BASE_TEXT, list(trap.fragments),
                                      page_size=PAGE_SIZE).reconstruction_signature()
        sig2 = rebuild_from_fragments(BASE_TEXT, list(trap.fragments),
                                      page_size=PAGE_SIZE).reconstruction_signature()
        self.assertEqual(sig1, sig2)
        self.assertEqual(sig1, expected_signature())

    def test_fragment_digest_tampering_rejected(self):
        frags = make_fragments(CORRECTION_CMD, correction_envelope(), 3)
        bad = Fragment(
            cmd_id=frags[-1].cmd_id,
            index=frags[-1].index,
            count=frags[-1].count,
            data=frags[-1].data.replace("绿", "X", 1) if "绿" in frags[-1].data
            else frags[-1].data[:-1] + "X",
            digest=frags[-1].digest,
        )
        ingest = ArchiveIngest(base_text=BASE_TEXT)
        for f in frags[:-1]:
            ingest.feed_fragment(f)
        with self.assertRaises(ValueError):
            ingest.feed_fragment(bad)

    def test_issue_marker_itself_can_be_single_fragment_chopped_at_byte_level(self):
        # 签发标记即使只编为 1 个逻辑分片，其帧也能被逐字节切碎续收
        f1 = make_fragments(CUTOFF_CMD, cutoff_issue_envelope(), 1)[0]
        fc = make_fragments(CORRECTION_CMD, correction_envelope(), 2)
        f2 = make_fragments(NEW_CMD, new_issue_envelope(), 1)[0]
        # 时序：I1 整条先于更正末片确认
        schedule = (fc[0], f1, fc[1], f2)
        ingest = ArchiveIngest(base_text=BASE_TEXT, page_size=PAGE_SIZE)
        wire = fragments_to_wire(schedule)
        for i in range(0, len(wire), 1):  # 逐字节
            ingest.feed_bytes(wire[i:i + 1])
        self.assertEqual([c.cmd_id for c in ingest.table],
                         [CUTOFF_CMD, CORRECTION_CMD, NEW_CMD])
        assert_canonical_samples(self, ingest)

    def test_archive_direct_signing_path_matches_transport_result(self):
        # 不经传输层，直接用档案 API 按确认次序签发，结论必须一致
        arch = SampleArchive(BASE_TEXT, page_size=PAGE_SIZE)
        arch.sign(CUTOFF_ISSUE_NO, table_seq=0, arrival=10)
        from proof_editor.events import Delete, Insert

        arch.engine.apply(Delete("editor-li", start_node=3, length=1))
        arch.engine.apply(Insert("editor-li", prev_node=2, text="绿"))
        arch.sign(NEW_ISSUE_NO, table_seq=2, arrival=20)
        self.assertEqual(arch.get(CUTOFF_ISSUE_NO).text, OLD_TEXT)
        self.assertEqual(arch.get(NEW_ISSUE_NO).text, NEW_TEXT)
        adoption = arch.first_adoption(corrected_text="绿")
        self.assertEqual(adoption.issue_no, NEW_ISSUE_NO)

    def test_confirmation_order_is_authoritative_when_completion_flips(self):
        # 反面对照：若更正末片先于截止签发标记末片到齐，则更正先确认、
        # 截止签发确认时更正已在档 -> QF-2026-001 必须直接是更正后写法。
        # 系统服从“整条确认时刻”，而不是按命令名字硬编码谁旧谁新。
        fc = make_fragments(CORRECTION_CMD, correction_envelope(), 2)
        f1 = make_fragments(CUTOFF_CMD, cutoff_issue_envelope(), 2)
        f2 = make_fragments(NEW_CMD, new_issue_envelope(), 1)
        schedule = (fc[0], fc[1], f1[0], f1[1], f2[0])
        ingest = rebuild_from_fragments(BASE_TEXT, schedule, page_size=PAGE_SIZE)

        self.assertEqual([c.cmd_id for c in ingest.table],
                         [CORRECTION_CMD, CUTOFF_CMD, NEW_CMD])
        self.assertEqual(ingest.archive.get(CUTOFF_ISSUE_NO).text, NEW_TEXT)
        self.assertEqual(ingest.archive.get(NEW_ISSUE_NO).text, NEW_TEXT)
        adoption = ingest.archive.first_adoption(corrected_text="绿")
        self.assertEqual(adoption.issue_no, CUTOFF_ISSUE_NO)


if __name__ == "__main__":
    unittest.main(verbosity=2)
