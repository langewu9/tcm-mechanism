"""Cross-layer regression for opt-in local search rewriting."""
import io
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.core.models import AnalysisTask
from apps.core.services.query_rewrite import query_rewrite_available, rewrite_query_terms
from apps.core.tasks import run_research_assistant_task


MODEL = {
    "CASE_MODEL_BASE_URL": "http://127.0.0.1:8086/v1",
    "CASE_MODEL_NAME": "ZhongJing-3-1.5B-V2",
    "CASE_MODEL_VERSION": "fixture-v1",
    "CASE_MODEL_API_KEY": "fixture-key",
    "ASSISTANT_MODEL_PROFILE": "zhongjing",
}
ORAL = "肺纤维化中走动以后就喘得厉害的记录"


def reply(terms):
    return io.BytesIO(json.dumps({
        "choices": [{"message": {"content": json.dumps(terms, ensure_ascii=False)}, "finish_reason": "stop"}]
    }, ensure_ascii=False).encode())


@override_settings(**MODEL)
class QueryRewriteUnitTests(SimpleTestCase):
    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_protected_conditions_dont_reach_the_model(self, opener):
        for q in (
            "肺纤维化有没有原话写“走动后气短”",
            "肺纤维化记录二诊是不是睡觉会咳",
            "肺纤维化否认咯血但走动后喘",
            "肺纤维化晚上或走动时喘",
            "肺纤维化肺医案夜间气短",
            "帮我看晚上手脚发冷，姓名李某",
        ):
            with self.subTest(question=q):
                self.assertEqual(rewrite_query_terms(q), {"status": "not_needed"})
        opener.assert_not_called()

    @override_settings(CASE_MODEL_BASE_URL="https://192.168.10.10:8086/v1")
    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_never_rewrites_at_non_loopback_endpoint(self, opener):
        self.assertFalse(query_rewrite_available())
        self.assertEqual(rewrite_query_terms(ORAL), {"status": "unavailable"})
        opener.assert_not_called()

    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_only_question_sent_and_terms_must_be_in_vocabulary(self, opener):
        opener.return_value.open.return_value = reply(["活动后", "气短", "气短"])
        self.assertEqual(rewrite_query_terms(ORAL), {"status": "applied", "terms": ["活动后", "气短"]})
        call = opener.return_value.open.call_args
        self.assertEqual(call.kwargs["timeout"], 3)
        req = call.args[0]
        self.assertEqual(req.full_url, "http://127.0.0.1:8086/v1/chat/completions")
        messages = json.loads(req.data)["messages"]
        self.assertEqual(messages[1], {"role": "user", "content": ORAL})
        self.assertNotIn("evidence", json.loads(req.data))
        for invalid in (["不在词表"], ["胸痛", "气短", "胸闷", "咳嗽"], {"q": "气短"}):
            opener.return_value.open.return_value = reply(invalid)
            self.assertEqual(rewrite_query_terms(ORAL), {"status": "unavailable"})
        opener.return_value.open.return_value = reply([])
        self.assertEqual(rewrite_query_terms(ORAL), {"status": "no_terms"})
        opener.return_value.open.side_effect = TimeoutError()
        self.assertEqual(rewrite_query_terms(ORAL), {"status": "unavailable"})


@override_settings(**MODEL)
class AssistantRewriteAPITests(APITestCase):
    databases = {"default", "case_rag"}

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="rewrite-fixture")
        self.client.force_authenticate(self.user)
        release = RagCorpusRelease.objects.using("case_rag").create(
            name="synthetic", version="2026-01", workbook_name="synthetic", checksum_sha256="a" * 64,
        )
        self.case = CaseCorpusDocument.objects.using("case_rag").create(
            release=release, source_record_id="fixture-1", source_sheet="fixture", title="fixture-1",
            category="fibrosis_test", original_text="诊次：二诊\n活动后气短。RECORD_NOT_SENT",
            search_text="肺纤维化\n活动后气短。", content_sha256="b" * 64, structured_data={"诊次": "二诊"},
        )
        CaseCorpusDocument.objects.using("case_rag").create(
            release=release, source_record_id="fixture-2", source_sheet="fixture", title="fixture-2",
            category="general", original_text="诊次：一诊\n活动后气短。", search_text="活动后气短。",
            content_sha256="c" * 64, structured_data={"诊次": "一诊"},
        )

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_checkbox_wires_through_api_and_worker_without_sending_evidence(self, opener, _enqueue):
        opener.return_value.open.return_value = reply(["活动后", "气短"])
        response = self.client.post(reverse("research-assistant"), {
            "question": ORAL, "entityIds": [], "caseCategory": "fibrosis_test", "rewriteQuery": True,
        }, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        task = AnalysisTask.objects.get(pk=response.data["id"])
        self.assertFalse(task.input_parameters["modelConsentRecorded"])
        self.assertTrue(task.input_parameters["queryRewriteRequested"])
        snap = task.input_parameters["evidenceSnapshot"]
        self.assertEqual(snap["caseCorpus"]["queryRewrite"], {"status": "applied", "terms": ["活动后", "气短"]})
        self.assertEqual(snap["caseCorpus"]["matchedCount"], 1)
        self.assertEqual([row["id"] for row in snap["cases"]], [self.case.pk])
        self.assertEqual(snap["cases"][0]["visitStage"], "二诊")
        self.assertNotIn(b"RECORD_NOT_SENT", opener.return_value.open.call_args.args[0].data)
        self.assertEqual(run_research_assistant_task.run(task.pk)["status"], AnalysisTask.Status.SUCCEEDED)
        task.refresh_from_db()
        self.assertEqual(task.result["model"], None)
        self.assertEqual(task.result["evidence"]["caseCorpus"]["queryRewrite"]["status"], "applied")
        opener.return_value.open.assert_called_once()

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_off_by_default_and_does_not_expand_non_fibrosis_scope(self, opener, _enqueue):
        for payload in (
            {"question": ORAL},
            {"question": "走动后喘得厉害", "caseCategory": "general", "rewriteQuery": True},
        ):
            response = self.client.post(reverse("research-assistant"), {"entityIds": [], **payload}, format="json")
            self.assertEqual(response.status_code, 202, response.data)
        opener.assert_not_called()

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    @patch("apps.core.services.query_rewrite.urllib.request.build_opener")
    def test_supplementary_no_matches_keeps_original_evidence(self, opener, _enqueue):
        opener.return_value.open.return_value = reply(["咯血"])
        CaseCorpusDocument.objects.using("case_rag").filter(pk=self.case.pk).update(
            original_text="走动以后喘得厉害。活动后气短。", search_text="走动以后喘得厉害。活动后气短。"
        )
        response = self.client.post(reverse("research-assistant"), {
            "question": ORAL, "entityIds": [], "caseCategory": "fibrosis_test", "rewriteQuery": True
        }, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        snap = AnalysisTask.objects.get(pk=response.data["id"]).input_parameters["evidenceSnapshot"]
        self.assertEqual(snap["caseCorpus"]["queryRewrite"]["status"], "no_matches")
        self.assertEqual([row["id"] for row in snap["cases"]], [self.case.pk])
