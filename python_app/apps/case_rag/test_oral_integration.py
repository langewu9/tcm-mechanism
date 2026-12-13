from copy import deepcopy
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import oral_search, services, vector_search
from .models import CaseCorpusDocument, RagCorpusRelease


class OralConditionIntegrationTests(TestCase):
    databases = {"case_rag", "default"}
    q = "找脑梗死医案，半边手脚使不上劲的记录"

    def setUp(self):
        self.release = RagCorpusRelease.objects.using("case_rag").create(
            name="合成", version="oral-v1", workbook_name="synthetic", checksum_sha256="f" * 64,
        )

    def row(self, key, text, dx, group="stroke"):
        return CaseCorpusDocument.objects.using("case_rag").create(
            release=self.release, source_record_id=key, category=group, source_sheet="fixture",
            title=key, original_text=text, search_text=text, content_sha256="c" * 64,
            structured_data={"西医诊断": dx},
        )

    @staticmethod
    def params(q, snapshot, category=""):
        return {"question": q, "caseCategory": category,
                "evidenceSnapshot": {"caseCorpus": snapshot, "cases": snapshot["documents"]}}

    @override_settings(CASE_ORAL_CONDITIONS_ENABLED=True)
    def test_source_promotion_is_readonly_and_frozen_over_pages(self):
        for i in range(7):
            self.row(f"confirmed-{i}", "主诉：右侧肢体无力。", "脑梗死")
        wrong = self.row("unrelated", f"医案摘要：{self.q}。", "脑出血")
        with patch.object(vector_search, "search", side_effect=AssertionError("not opted in")):
            result = services.build_case_snapshot(self.q, assistant=True)
            saved = result["conditionRetrieval"]
            self.assertEqual(saved["category"], "stroke")
            self.assertEqual(len(saved["candidateIds"]), 7)
            self.assertNotIn(wrong.pk, saved["candidateIds"])
            self.assertEqual(result["browsableCount"], 8)
            self.assertTrue(all(x["title"].startswith("confirmed") for x in result["documents"]))
            params = self.params(self.q, result)
            with override_settings(CASE_ORAL_CONDITIONS_ENABLED=False), patch.object(
                oral_search, "plan", side_effect=AssertionError("must not replan saved tasks"),
            ):
                pages = [services.assistant_case_page(params, p) for p in (1, 2, 2)]
            self.assertEqual(pages[0]["results"], result["documents"])
            self.assertEqual(pages[1], pages[2])
            ids = {x["id"] for page in pages[:2] for x in page["results"]}
            self.assertEqual(len(ids), 8)
            self.assertIn(wrong.pk, ids)

    @override_settings(CASE_ORAL_CONDITIONS_ENABLED=True)
    def test_strict_and_conflicting_scope_retain_legacy_behavior(self):
        self.row("stroke", "主诉：右侧肢体无力。", "脑梗死")
        self.row("stomach", "主诉：胃痛。", "胃炎", group="stomach")
        self.row("pulmonary", "主诉：咳嗽、咯痰。", "肺炎", group="pulmonary")
        def query(question, cat):
            return services.build_case_snapshot(question, category=cat, assistant=True)
        qs = [(self.q, "stomach"), ("找脑梗死医案，否认右侧肢体无力", ""),
              ("检索咳嗽伴咳痰的肺系医案，查看原文依据。", "")]
        with override_settings(CASE_ORAL_CONDITIONS_ENABLED=False):
            baseline = [query(*qs0) for qs0 in qs]
        self.assertEqual([query(*qs0) for qs0 in qs], baseline)
        self.assertEqual(baseline[-1]["matchedCount"], 1)
        self.assertNotIn("conditionRetrieval", services.build_case_snapshot(self.q))

    @override_settings(CASE_ORAL_CONDITIONS_ENABLED=True)
    def test_snapshot_rejects_cross_scope_id_and_unknown_version(self):
        known = self.row("stroke", "主诉：右侧肢体无力。", "脑梗死")
        foreign = self.row("stomach", "主诉：胃痛。", "胃炎", group="stomach")
        r = services.build_case_snapshot(self.q, assistant=True)
        self.assertIn(known.pk, r["conditionRetrieval"]["candidateIds"])
        for key, change in (("candidateIds", [foreign.pk]), ("version", True), ("category", None)):
            with self.subTest(key=key):
                bad = deepcopy(r)
                bad["conditionRetrieval"][key] = change
                with self.assertRaises(services.CaseCorpusUnavailable):
                    services.assistant_case_page(self.params(self.q, bad), 2)

    @override_settings(CASE_ORAL_CONDITIONS_ENABLED=True)
    def test_optional_vector_uses_same_scope_and_deduplicates(self):
        proof = self.row("source-backed", "主诉：右侧肢体无力。", "脑梗死")
        extra = self.row("vector-only", "主诉：言语不清。", "脑梗死")
        foreign = self.row("outside-scope", "主诉：胃痛。", "胃炎", group="stomach")
        with patch.object(vector_search, "search", return_value=([proof.pk, extra.pk, foreign.pk], True)):
            result = services.build_case_snapshot(self.q, assistant=True, use_vector=True)
        self.assertEqual([x["id"] for x in result["documents"]], [proof.pk, extra.pk])
        self.assertEqual(result["matchedCount"], 2)
        self.assertEqual(result["vectorRetrieval"]["addedCount"], 1)
        self.assertFalse(result["documents"][0].get("vectorOnly"))
        self.assertTrue(result["documents"][1]["vectorOnly"])
        self.assertEqual(services.assistant_case_page(self.params(self.q, result), 1)["results"], result["documents"])
