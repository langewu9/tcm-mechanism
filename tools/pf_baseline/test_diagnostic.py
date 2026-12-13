"""Synthetic tests. No model, credential, corpus or network required."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dataset import render
from diagnose import ARMS, EXAMPLES, bind, checked, inputs, measure, payload
from diagnostic_score import compare, copy_summary, polarity
from entity_probe import LABELS, TEXT_CASES, counts, extract, mentions, metrics
from evaluate import request
from protocol import intent, sample, setup_project
from retrieval import sentences


def choice(text, finish="stop"):
    return {"message": {"content": text}, "finish_reason": finish}


class DiagnosticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup_project()
        cls.query = intent(("合成提问", "未指定", "气短", "未指定", "复诊", "否定"))
        cls.quote = render("合成双词选择", ["合成甲", "合成乙"], "Q2")
        cls.copy = sample("visit", "只摘录原句", "请摘录一诊。\n一诊：甲文\n二诊：乙文", "甲文",
                          sources=[{"text": "甲文", "group": "x"}, {"text": "乙文", "group": "x"}])

    def test_no_target_or_metadata_in_payload(self):
        for arm in ARMS:
            row = {"selector": self.quote, "visit": self.copy, "field": {**self.copy, "task": "field"}}.get(arm, self.query)
            after = {**row, "messages": row["messages"][:2] + [{"role": "assistant", "content": "变更标签"}],
                     "sources": [], "terms": [], "column": "无关字段"}
            self.assertEqual(payload(after, arm), payload(row, arm))
            self.assertNotEqual(bind(row, arm)["item_sha256"], bind(after, arm)["item_sha256"])
            self.assertEqual(payload(row, arm)["messages"][1], row["messages"][1])
            self.assertEqual([m["role"] for m in payload(row, arm)["messages"]], ["system", "user"])

    def test_paired_prompts(self):
        for row, arm in ((self.query, "examples"), (self.quote, "selector")):
            body = payload(row, arm)
            self.assertNotEqual(body["messages"][0], request(row)["messages"][0])
            body["messages"][0] = row["messages"][0]
            self.assertEqual(body, request(row))
        self.assertEqual(payload(self.query, "free"), {k: v for k, v in request(self.query).items() if k != "grammar"})
        self.assertEqual(len(set(EXAMPLES)), 4)
        self.assertEqual(measure(self.query, "binary", choice("否定"))["pred"], "否定")
        self.assertIsNone(measure(self.query, "binary", choice("解释"))["pred"])
        self.assertIsNone(measure(self.query, "free", choice("未指定|气短|未指定|复诊|否定", "length"))["pred"])

    def test_contains_is_not_exclusive_or_exact(self):
        records = [measure(self.copy, "visit", choice(text, reason)) for text, reason in [
            ("甲文", "stop"), ("甲文和乙文", "stop"), ("一诊：甲文", "length"), ("乙文", "stop"), ("空", "stop")]]
        self.assertNotIn("甲文", json.dumps(records, ensure_ascii=False))
        self.assertEqual(copy_summary(records), {"n": 5, "exact": 1, "contains": 3, "contains_other": 2, "both": 1,
                                                  "only_target_present": 2, "neither": 1, "limit_reached": 1})

    def test_stable_group_sample_and_resume(self):
        rows = [{**self.copy, "id": str(i), "sources": [{"group": i // 2}]} for i in range(40)]
        with TemporaryDirectory() as tmp, patch("diagnose.cases_for", return_value=rows):
            folder = Path(tmp)
            a = inputs(folder, "visit")
            rows.reverse()
            self.assertEqual(a, inputs(folder, "visit"))
            self.assertEqual(len({r["sources"][0]["group"] for r in a}), 12)
            records = [bind(a[0], "visit")]
            path = folder / "visit.diagnostic.jsonl"
            path.write_text(json.dumps(records[0]))
            self.assertEqual(checked(folder, folder, "visit", partial=True)[1], records)
            with self.assertRaises(ValueError):
                checked(folder, folder, "visit")
            path.write_text(json.dumps(bind(a[1], "visit")))
            with self.assertRaises(ValueError):
                checked(folder, folder, "visit", partial=True)

    def test_f1_and_aggregation(self):
        total = 0
        for text, labels in TEXT_CASES:
            expected = mentions(labels)
            self.assertTrue(all(text.count(s) == 1 for _, s in expected))
            lines = "\n".join(k + "：" + "、".join(labels[k]) for k in LABELS)
            self.assertEqual(mentions(extract(lines)), expected)
            total += len(expected)
        self.assertEqual(total, 49)
        self.assertEqual(metrics(*counts({("症", "甲"), ("症", "乙")}, {("病", "甲"), ("症", "乙")}))["f1"], 0.5)
        self.assertEqual(polarity([("肯定", None), ("否定", "否定")])["否定"]["correct"], 1)
        with self.assertRaises(ValueError):
            compare([(1, "甲", "乙")], [(2, "甲", "甲")])

    def test_literal_support_never_joins_sentences(self):
        passage = "主诉：干咳。\n现病史：气短；夜间加重。\n处方：合成样例"
        self.assertEqual(list(sentences(passage)), ["干咳", "气短", "夜间加重"])


if __name__ == "__main__":
    unittest.main()
