"""Exercise the actual output contract and pair scoring with synthetic passages only."""
import unittest

from dataset import render, rotate
from evaluate import classify, identity, request, stream_copy, validate_copy, verify_run
from protocol import MODEL, digest, encode, intent, sample, setup_project
from score import copy_metrics, selection, stability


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

    @staticmethod
    def copy_item(task, reverse=False, group="demo"):
        field = task == "field"
        rows = [
            {"group": group, "stage": "一诊", "doc": "d1", "field": "主诉", "text": "合成主诉。"},
            {"group": group, "stage": "一诊" if field else "二诊", "doc": "d1" if field else "d2",
             "field": "方药", "text": "合成药 10克。"},
        ]
        if reverse:
            rows.reverse()
        by = "field" if field else "stage"
        target = "方药" if field else "二诊"
        material = "\n".join(s[by] + "：" + s["text"] for s in rows)
        return sample(task, "只抄出原文", "摘录" + target + "。\n" + material, "合成药 10克。",
                      sources=rows, **({"column": target, "kind": "药"} if field else {"stage": target}))

    def test_blind_copy_and_frozen_labels(self):
        for task in ("field", "visit"):
            row = self.copy_item(task)
            validate_copy(row)
            req = request(row)
            changed = {**row, "messages": row["messages"][:2] + [{"content": "错" * 100}], "sources": []}
            self.assertEqual(request(changed), req)
            self.assertNotIn("grammar", req)
            self.assertEqual(req["messages"], row["messages"][:2])
            self.assertEqual(req["max_tokens"], 512)
            with self.assertRaises(ValueError):
                validate_copy({**row, "messages": changed["messages"]})
            other = self.copy_item(task)
            other["sources"][1]["group"] = "unrelated"
            with self.assertRaises(ValueError):
                validate_copy(other)
            other = self.copy_item(task)
            other["sources"][1]["doc"] = "d2" if task == "field" else "d1"
            with self.assertRaises(ValueError):
                validate_copy(other)

    def test_single_line_contract_before_streaming(self):
        for task in ("field", "visit"):
            label = "field" if task == "field" else "stage"
            for key, value in [("text", ""), ("text", " 前导"), ("text", "末尾 "),
                               ("text", "甲\n丙：乙"), (label, "甲\r乙"), (label, "甲：乙")]:
                item = self.copy_item(task)
                item["sources"][0][key] = value
                with self.assertRaisesRegex(ValueError, "single-line"):
                    validate_copy(item)

    def test_verbatim_only(self):
        row = self.copy_item("field")
        def reply(text, reason="stop"):
            return classify(row, {"message": {"content": text}, "finish_reason": reason})
        self.assertEqual(reply("  合成药 10克。\n"), digest("合成药 10克。"))
        self.assertIsNone(reply("合成药 10克。", "length"))
        self.assertIsNone(reply("   "))
        for wrong in ("合成药 10g。", "合成药10克。", "方药：合成药 10克。", "合成药 10克", "合成主诉。合成药 10克。"):
            result = copy_metrics([row], [dict(identity(row), prediction=reply(wrong), truncated=False)])
            self.assertEqual(result["correct"], 0)

    def test_prefix_check_never_accepts_before_stop(self):
        def event(text, reason=None):
            choice = {"delta": {"content": text}, "finish_reason": reason}
            return b"data: " + encode({"model": MODEL, "choices": [choice]}).encode()

        row = self.copy_item("field")
        material = request(row)["messages"][1]["content"]
        for candidate in row["sources"]:
            text = candidate["text"]
            events = [event(c) for c in " " + text + " "]
            with self.assertRaises(RuntimeError):
                stream_copy(events + [b"data: [DONE]"], material)
            self.assertEqual(classify(row, stream_copy(events + [event("", "stop")], material)), digest(text))
            self.assertEqual(classify(row, stream_copy(events + [event("多余")], material)), "mismatch")
            self.assertIsNone(classify(row, stream_copy(events + [event("", "length")], material)))

    def test_copy_scoring(self):
        for task in ("field", "visit"):
            rows = [self.copy_item(task), self.copy_item(task, reverse=True)]
            validate_copy(rows[1])
            predictions = [dict(identity(row), prediction=digest(row["sources"][0]["text"]), truncated=False)
                           for row in rows]
            self.assertEqual([copy_metrics(rows, predictions)[k] for k in ("correct", "always_first", "copied_other_line")],
                             [1, 1, 1])
            with self.assertRaises(ValueError):
                copy_metrics(rows, predictions[::-1])
            with self.assertRaises(ValueError):
                copy_metrics(rows, predictions[:1])
            predictions[0].update(prediction=None, truncated=True)
            metrics = copy_metrics(rows, predictions)
            self.assertEqual((metrics["truncated"], metrics["invalid"], metrics["percent"]), (1, 1, 50))
            if task == "field":
                self.assertEqual(metrics["by_kind"]["药"]["correct"], 1)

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
