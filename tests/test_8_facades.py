"""兼容门面：不同命名口径下都能拿到留样档案与首字定位能力。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proof_editor.retention import (
    RetentionArchive,
    RetainedSample,
    IssueRecord,
    create_retention_archive,
    retain_issue,
    retrieve_sample,
    compare_issues,
    find_first_adoption,
)
from proof_editor.issuance import (
    IssuanceIngest,
    IssueFragment,
    FragmentAssembler,
    reconstruct_archive,
)
from proof_editor.diff import first_effective_char
from proof_editor.events import Delete, Insert
from proof_editor.boundary import (
    BASE_TEXT,
    CUTOFF_ISSUE_NO,
    NEW_ISSUE_NO,
    build_trap_schedule,
    run_trap,
)


class FacadeTests(unittest.TestCase):
    def test_retention_facade_end_to_end(self):
        arch = create_retention_archive(BASE_TEXT, page_size=4)
        self.assertIsInstance(arch, RetentionArchive)
        retain_issue(arch, CUTOFF_ISSUE_NO, signed_by="w")
        arch.engine.apply(Delete("l", start_node=3, length=1))
        arch.engine.apply(Insert("l", prev_node=2, text="绿"))
        retain_issue(arch, NEW_ISSUE_NO, signed_by="w")

        old = retrieve_sample(arch, CUTOFF_ISSUE_NO)
        new = retrieve_sample(arch, NEW_ISSUE_NO)
        self.assertIsInstance(old, RetainedSample)
        self.assertIsInstance(new, IssueRecord)
        self.assertEqual(old.text, "春风又到江南岸")
        self.assertEqual(new.text, "春风又绿江南岸")

        comp = compare_issues(arch, CUTOFF_ISSUE_NO, NEW_ISSUE_NO)
        self.assertEqual(comp.first_effective.effective_node, 7)
        adoption = find_first_adoption(arch, corrected_text="绿")
        self.assertEqual(adoption.issue_no, NEW_ISSUE_NO)

    def test_issuance_facade_rebuilds_trap(self):
        trap = build_trap_schedule(seed=3)
        ingest = run_trap(trap, byte_chop=False)
        self.assertIsInstance(ingest, IssuanceIngest)
        self.assertTrue(all(isinstance(f, IssueFragment) for f in trap.fragments))
        self.assertIsInstance(ingest.reassembler, FragmentAssembler)

        rebuilt = reconstruct_archive(
            BASE_TEXT, list(trap.fragments), page_size=4
        )
        self.assertEqual(
            [s.text for s in rebuilt.archive.samples],
            ["春风又到江南岸", "春风又绿江南岸"],
        )

    def test_diff_facade_first_char(self):
        info = first_effective_char("春风又到江南岸", "春风又绿江南岸",
                                   old_ids=(0, 1, 2, 3, 4, 5, 6),
                                   new_ids=(0, 1, 2, 7, 4, 5, 6))
        self.assertEqual(info, {"char": "绿", "position": 3, "node": 7,
                               "tag": "replace", "side": "new"})
        self.assertIsNone(first_effective_char("abc", "abc"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
