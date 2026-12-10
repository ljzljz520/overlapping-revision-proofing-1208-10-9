"""留样档案基础能力：签发号回溯、冻结全文与页序、并页比对、首字定位、
首次采纳追溯、JSON 落盘重开、浏览器界面。

边界陷阱（半截更正跨截止点）在 test_6_boundary_cutoff 中专门矩阵压测；
200 万事件/50 留样/2 秒在 test_7_archive_performance 中压测。
"""

import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.archive import (
    SampleArchive,
    IssueMarker,
    paginate,
)
from proof_editor.boundary import (
    BASE_TEXT,
    CUTOFF_ISSUE_NO,
    NEW_ISSUE_NO,
    NEW_TEXT,
    CORRECTION_CMD,
    build_trap_schedule,
    run_trap,
)
from proof_editor.diffpage import render_diff_html, render_issue_html
from proof_editor.events import Insert
from proof_editor.web import start_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def boundary_archive(seed=1, byte_chop=False):
    trap = build_trap_schedule(seed)
    return run_trap(trap, seed=seed, byte_chop=byte_chop).archive


class PaginationTests(unittest.TestCase):
    def test_paginate_aligns_nodes_and_keeps_page_order(self):
        text = "abcdefg"
        ids = tuple(range(100, 107))
        pages = paginate(text, ids, page_size=3)
        self.assertEqual([p.text for p in pages], ["abc", "def", "g"])
        self.assertEqual([p.index for p in pages], [0, 1, 2])
        self.assertEqual([p.node_ids for p in pages], [(100, 101, 102),
                                                       (103, 104, 105),
                                                       (106,)])
        self.assertEqual([(p.start, p.end) for p in pages],
                         [(0, 3), (3, 6), (6, 7)])

    def test_empty_document_has_one_empty_page(self):
        pages = paginate("", (), page_size=4)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].text, "")


class SignAndRetrieveTests(unittest.TestCase):
    def test_issue_number_retrieves_complete_frozen_edition(self):
        arch = SampleArchive(base_text="甲乙丙丁戊", page_size=2)
        s1 = arch.sign(IssueMarker("QF-001", signed_by="alice", title="首期"))
        self.assertEqual(s1.text, "甲乙丙丁戊")
        self.assertEqual(s1.page_texts(), ("甲乙", "丙丁", "戊"))
        self.assertEqual([p.node_ids for p in s1.pages],
                         [(0, 1), (2, 3), (4,)])

        # 签发之后继续修订，旧留样必须原样冻结
        arch.engine.apply(Insert("bob", prev_node=4, text="己"))
        s2 = arch.sign(IssueMarker("QF-002", signed_by="bob"))
        self.assertEqual(s2.text, "甲乙丙丁戊己")
        self.assertEqual(arch.get("QF-001").text, "甲乙丙丁戊")
        self.assertEqual(arch.get("QF-001").page_texts(), ("甲乙", "丙丁", "戊"))
        self.assertIs(arch.get("QF-001"), s1)
        self.assertIs(arch["QF-002"], s2)
        self.assertEqual(arch.issue_numbers(), ["QF-001", "QF-002"])
        self.assertIn("QF-001", arch)

    def test_unknown_and_duplicate_issue_number(self):
        arch = SampleArchive("abc")
        arch.sign("QF-1")
        with self.assertRaises(KeyError):
            arch.get("QF-404")
        with self.assertRaises(ValueError):
            arch.sign(IssueMarker("QF-1"))

    def test_samples_never_mutate_with_later_edits(self):
        arch = boundary_archive()
        old = arch.get(CUTOFF_ISSUE_NO)
        old_sig = (old.text, old.node_ids, old.page_texts(), old.content_hash)
        arch.engine.apply(Insert("intruder", prev_node=-1, text="X"))
        arch.sign("QF-EXTRA")
        again = arch.get(CUTOFF_ISSUE_NO)
        self.assertEqual((again.text, again.node_ids, again.page_texts(),
                          again.content_hash), old_sig)


class CompareAndAdoptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arch = boundary_archive(seed=3)

    def test_one_char_substitution_locates_first_effective_char(self):
        comp = self.arch.compare(CUTOFF_ISSUE_NO, NEW_ISSUE_NO)
        self.assertTrue(comp.diff.changed)
        first = comp.first_effective
        self.assertIsNotNone(first)
        self.assertEqual(first.tag, "replace")
        self.assertEqual(first.effective_side, "new")
        self.assertEqual(first.effective_pos, 3)
        self.assertEqual(first.effective_node, 7)  # “绿”的稳定节点 id
        self.assertEqual(first.new.text, "绿")
        self.assertEqual(first.old.text, "到")
        # 全文只有这一处差异
        self.assertEqual(len(comp.diff.hunks), 1)
        # 差异落在第 1 页（页宽 4），页内位置 3
        page0 = comp.pages[0]
        self.assertEqual(page0.diff.first.effective_pos, 3)
        self.assertEqual(page0.diff.first.effective_node, 7)
        self.assertEqual(comp.pages[1].diff.hunks, ())

    def test_diff_html_anchors_first_effective_char(self):
        comp = self.arch.compare(CUTOFF_ISSUE_NO, NEW_ISSUE_NO)
        page = render_diff_html(comp)
        self.assertIn('id="first-effective-char"', page)
        # 锚点必须落在节点 7 的“绿”字 span 上
        m = re.search(
            r'<span class="ch replace-new first-effective" data-node="7" '
            r'data-pos="3" id="first-effective-char">绿</span>',
            page,
        )
        self.assertIsNotNone(m, "差异页首字锚点标记不正确")
        self.assertIn("#first-effective-char", page)
        # 旧字以删除线样式呈现
        self.assertIn("replace-old", page)

    def test_issue_page_html_lists_all_pages_with_node_data(self):
        page = render_issue_html(self.arch.get(CUTOFF_ISSUE_NO))
        self.assertIn('data-node="3" data-pos="3">到</span>', page)
        self.assertIn("第 1 页", page)
        self.assertIn("第 2 页", page)

    def test_identical_versions_have_no_first_change(self):
        comp = self.arch.compare(NEW_ISSUE_NO, NEW_ISSUE_NO)
        self.assertIsNone(comp.first_effective)
        self.assertIn("逐字一致", render_diff_html(comp))

    def test_first_adoption_by_corrected_text_and_node(self):
        adoption = self.arch.first_adoption(corrected_text="绿")
        self.assertEqual(adoption.issue_no, NEW_ISSUE_NO)
        self.assertEqual(adoption.previous_issue_no, CUTOFF_ISSUE_NO)
        self.assertEqual(adoption.first_effective.effective_node, 7)

        adoption_node = self.arch.first_adoption(node_id=7)
        self.assertEqual(adoption_node.issue_no, NEW_ISSUE_NO)

        # 旧写法“到”在截止签发里就已存在
        old_adoption = self.arch.first_adoption(corrected_text="到")
        self.assertEqual(old_adoption.issue_no, CUTOFF_ISSUE_NO)

        with self.assertRaises(LookupError):
            self.arch.first_adoption(corrected_text="不存在的更正字")

    def test_adoption_traced_through_confirmation_command_order(self):
        # 用传输层跑一遍，拿到更正指令在确认表中的序号（矩阵场景下必为 1）
        from proof_editor.boundary import build_trap_schedule, run_trap

        ingest = run_trap(build_trap_schedule(seed=5), byte_chop=False)
        cmd = ingest.command_by_id(CORRECTION_CMD)
        self.assertEqual(cmd.order, 1)
        self.assertEqual(ingest.introduced_nodes(CORRECTION_CMD), (7,))
        adoption = ingest.archive.adoption_for_command(
            cmd.order,
            introduced_nodes=(7,),
            corrected_text="绿",
        )
        self.assertEqual(adoption.issue_no, NEW_ISSUE_NO)
        self.assertEqual(adoption.first_effective.effective_pos, 3)

    def test_adoption_scan_can_start_after_a_given_issue(self):
        adoption = self.arch.first_adoption(
            corrected_text="绿", of_issue=CUTOFF_ISSUE_NO
        )
        self.assertEqual(adoption.issue_no, NEW_ISSUE_NO)


class ArchivePersistenceTests(unittest.TestCase):
    def test_save_and_load_roundtrip_preserves_samples_and_verifies(self):
        arch = boundary_archive(seed=9)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "archive.json")
            arch.save_json(path)
            loaded = SampleArchive.load_json(path)

        self.assertEqual(loaded.issue_numbers(), arch.issue_numbers())
        for a, b in zip(arch.samples, loaded.samples):
            self.assertEqual(b.to_dict(), a.to_dict())
        # load 内部已做逐边界回放校验；再显式校验一次
        report = loaded.verify_samples()
        self.assertTrue(all(row["ok"] for row in report))
        self.assertEqual({row["issue_no"] for row in report},
                         {CUTOFF_ISSUE_NO, NEW_ISSUE_NO})

        # 重开后继续签发，序号与状态连续
        loaded.engine.apply(Insert("carol", prev_node=0, text="Z"))
        s3 = loaded.sign(IssueMarker("QF-2026-003", signed_by="carol"))
        self.assertIn("Z", s3.text)
        self.assertEqual(loaded.get(NEW_ISSUE_NO).text, NEW_TEXT)

    def test_archive_json_is_plain_utf8_and_inspectable(self):
        arch = boundary_archive(seed=11)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.json")
            arch.save_json(path)
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["base_text"], BASE_TEXT)
        self.assertEqual(len(doc["issues"]), 2)
        self.assertEqual(len(doc["events"]), 2)  # 删“到” + 补“绿”


class WebUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arch = boundary_archive(seed=13)
        cls.httpd, _ = start_server(cls.arch, host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path):
        return urllib.request.urlopen(self.base + path, timeout=5).read().decode("utf-8")

    def test_home_lists_issues_and_forms(self):
        body = self.get("/")
        self.assertIn("留样档案", body)
        self.assertIn(CUTOFF_ISSUE_NO, body)
        self.assertIn('action="/issue"', body)
        self.assertIn('action="/diff"', body)

    def test_issue_page_served_by_issue_number(self):
        body = self.get(f"/issue?no={CUTOFF_ISSUE_NO}")
        self.assertIn('data-node="3" data-pos="3">到</span>', body)
        body2 = self.get(f"/issue/{NEW_ISSUE_NO}")
        self.assertIn('data-node="7" data-pos="3">绿</span>', body2)

    def test_diff_page_served_with_anchor(self):
        body = self.get(f"/diff?a={CUTOFF_ISSUE_NO}&b={NEW_ISSUE_NO}")
        self.assertIn('id="first-effective-char"', body)
        self.assertIn(">绿</span>", body)

    def test_json_api(self):
        issue = json.loads(self.get(f"/api/issue?no={NEW_ISSUE_NO}"))
        self.assertEqual(issue["text"], NEW_TEXT)
        diff = json.loads(self.get(
            f"/api/diff?a={CUTOFF_ISSUE_NO}&b={NEW_ISSUE_NO}"
        ))
        self.assertEqual(diff["diff"]["first_effective"]["node"], 7)

    def test_unknown_issue_returns_404_json(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/api/issue?no=NO-SUCH")
        self.assertEqual(cm.exception.code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
