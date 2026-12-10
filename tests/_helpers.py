"""对拍辅助：引擎与黄金参考在每一步都必须严丝合缝。"""

from proof_editor.engine import Engine
from proof_editor.gold import Gold


def assert_same_state(testcase, eng: Engine, gold: Gold):
    eng_text, eng_ids = eng.render()
    gold_text, gold_ids = gold.render()
    testcase.assertEqual(eng_text, gold_text)
    testcase.assertEqual(eng_ids, gold_ids)

    eng_table = {r["seq"]: r for r in eng.revision_table()}
    for row in gold.revision_table():
        er = eng_table[row["seq"]]
        testcase.assertEqual(er["kind"], row["kind"])
        testcase.assertEqual(er["author"], row["author"])
        testcase.assertEqual(er["active"], row["active"])
        testcase.assertEqual(er["nodes"], row["nodes"])
        testcase.assertEqual(er["target_seq"], row["target_seq"])

    # 每个修订的字位定位两边一致
    for s in gold.order:
        el = eng.locate(s)
        gl = gold.locate(s)
        testcase.assertEqual(
            [(x["node"], x["final_position"], x["alive"],
              x["deleted_by"], tuple(sorted(x["original_position"].items())))
             for x in el],
            [(x["node"], x["final_position"], x["alive"],
              x["deleted_by"], tuple(sorted(x["original_position"].items())))
             for x in gl],
        )
