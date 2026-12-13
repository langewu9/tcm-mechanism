"""All fixtures are synthetic. Run from tools/pf_baseline with the project's Python."""
import json
import unittest
from collections import Counter

import dataset as ds
from protocol import setup_project


class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup_project()

    def test_stable_group_split(self):
        groups = {str(i): [1, 2] for i in range(307)}
        by_split = ds.partitions(groups)
        self.assertEqual(by_split, ds.partitions(dict(reversed(list(groups.items())))))
        self.assertEqual([len(rows) for rows in by_split.values()], [215, 31, 61])
        self.assertEqual(len(set().union(*by_split.values())), 307)

    def test_verbatim_offsets_and_exclusion(self):
        text = "合成记录\n主诉：干咳且气短\n备注：主诉：干咳且气短\n现病史：电话123456；  夜间胸闷。"
        fields = {"主诉": "干咳且气短", "诊次": "一诊", "现病史": "电话123456；  夜间胸闷。"}
        cases = {"fixture": [(0, "doc1", fields, text)]}
        rows = list(ds.spans(cases, cases))
        self.assertEqual([s["text"] for s in rows], ["干咳且气短", "夜间胸闷"])
        for row in rows:
            self.assertEqual(text[row["start"]:row["end"]], row["text"])
        fields["主诉"] = "合成的错误记录"
        with self.assertRaises(ValueError):
            list(ds.spans(cases, cases))

    def test_no_repeated_spans_or_questions(self):
        pools = {s: [{"text": "原句"}, {"text": t}] for s, t in
                 zip(ds.SPLITS, ["干咳，气短", "胸闷、乏力", "干咳 气短"])}
        isolated = ds.separate(pools)
        self.assertEqual(isolated["train"], [])
        self.assertEqual(isolated["test"], [{"text": "干咳 气短"}])
        ids = [{row["id"] for row in ds.intent_examples(split)} for split in ds.SPLITS]
        self.assertEqual([len(items) for items in ids], [864, 288, 48])
        self.assertEqual(len(set.union(*ids)), sum(map(len, ids)))

    def test_quote_gold_and_rotation(self):
        pool = [{"field": "主诉", "text": f"合成记录第{i}条，{term}", "doc": i, "group": str(i // 2)}
                for i, term in enumerate(["干咳气短", "胸闷乏力", "气短胸闷", "乏力干咳"] * 8)]
        rows = ds.quotes(pool, "test")
        self.assertEqual(Counter(r["messages"][2]["content"] for r in rows),
                         {"未提及": 16, "Q1": 12, "Q2": 12, "Q3": 12, "Q4": 12})
        for row in rows + list(map(ds.rotate, rows)):
            options = json.loads(row["messages"][1]["content"])["原句"]
            matches = [k for k, text in options.items() if all(term in text for term in row["terms"])]
            self.assertEqual(matches or ["未提及"], [row["messages"][2]["content"]])
            self.assertEqual(list(options.values()), [s["text"] for s in row["sources"]])


if __name__ == "__main__":
    unittest.main()
