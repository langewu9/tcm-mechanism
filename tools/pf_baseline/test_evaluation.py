"""Exercise the actual output contract and pair scoring with synthetic passages only."""
import unittest

from dataset import render, rotate
from evaluate import classify, identity, request, verify_run
from protocol import intent, setup_project
from score import selection, stability


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup_project()
        choices = ["合成干咳、气短", "合成干咳", "合成气短", "合成胸闷"]
        cls.row = render("哪句有干咳和气短？", choices, "Q1", terms=["干咳", "气短"],
                         sources=[{"doc": str(i), "text": v} for i, v in enumerate(choices)])

    def test_blind_request(self):
        payload = request(self.row)
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        changed = {**self.row, "messages": self.row["messages"][:2] + [{"content": "未提及"}], "sources": []}
        self.assertEqual(payload, request(changed))
        self.assertNotEqual(identity(self.row)["item_sha256"], identity(changed)["item_sha256"])

    def test_output_contract(self):
        def parse(content, reason="stop", row=self.row):
            return classify(row, {"message": {"content": content}, "finish_reason": reason})
        self.assertIsNone(parse(None))
        self.assertIsNone(parse("Q1", "length"))
        self.assertIsNone(parse("Q1\nQ1"))
        self.assertIsNone(parse("Q5"))
        self.assertEqual(parse("Q2\nQ1"), "Q2\nQ1")
        item = intent(("合成问句", "未指定", "气短", "未指定", "复诊", "否定"))
        self.assertIsNone(parse("气短", row=item))
        self.assertEqual(parse(item["messages"][2]["content"], row=item), "未指定|气短|未指定|复诊|否定")

    def test_complete_run_required(self):
        verify_run([self.row], [], partial=True)
        with self.assertRaises(ValueError):
            verify_run([self.row], [])
        with self.assertRaises(ValueError):
            verify_run([self.row], [dict(identity(self.row), request_sha256="different")])

    def test_exact_match_and_source_order(self):
        first = [(self.row, "Q1", "Q1")]
        second = [(rotate(self.row), "Q4", "Q4")]
        self.assertEqual(stability(first, second)["correct_both"], 1)
        same_index = [(rotate(self.row), "Q4", "Q1")]
        self.assertEqual(stability(first, same_index)["same_selection_including_abstentions"], 0)
        run = selection([(self.row, "Q1", "Q2\nQ1"), (self.row, "未提及", None)])
        self.assertEqual((run["correct"], run["invalid"], run["includes_gold"]), (0, 1, 1))


if __name__ == "__main__":
    unittest.main()
