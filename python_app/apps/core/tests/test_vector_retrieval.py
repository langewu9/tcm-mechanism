"""Opt-in, synthetic, offline tests through the authenticated assistant API."""
import io
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.core.models import AnalysisTask
from apps.core.services.research_assistant import _bounded_model_evidence
from apps.core.tasks import run_research_assistant_task


def reply(payload, status=200):
    response = io.BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
    response.status = status
    return response


@override_settings(CASE_VECTOR_BASE_URL="http://127.0.0.1:8097", CASE_ORAL_CONDITIONS_ENABLED=False)
class VectorRetrievalTests(APITestCase):
    databases = {"default", "case_rag"}
    question = "走几步就喘得厉害"

    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="vector-owner")
        self.client.force_authenticate(self.owner)
        self.release = RagCorpusRelease.objects.using("case_rag").create(
            name="合成", version="trial-v1", workbook_name="synthetic", checksum_sha256="a" * 64,
        )
        self.health = {"releaseVersion": self.release.version, "releaseChecksum": self.release.checksum_sha256}
        self.connection = self.enterContext(patch("apps.case_rag.vector_search.http.client.HTTPConnection"))
        self.http = self.connection.return_value
        self.http.getresponse.side_effect = AssertionError("Unexpected sidecar request")
        self.model = self.enterContext(patch("apps.core.services.research_assistant._validated_model_text"))
        self.enterContext(patch("apps.core.tasks.run_research_assistant_task.apply_async"))

    def row(self, key, text, category="pulmonary", release=None):
        return CaseCorpusDocument.objects.using("case_rag").create(
            release=release or self.release, source_record_id=key, source_sheet="fixture",
            category=category, title=key, original_text=text, search_text=text,
            content_sha256="b" * 64, structured_data={"主诉": text},
        )

    def task(self, **changes):
        data = {"question": self.question, "entityIds": [], "caseCategory": "pulmonary", **changes}
        response = self.client.post(reverse("research-assistant"), data, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        run_research_assistant_task.run(response.data["id"])
        task = AnalysisTask.objects.get(pk=response.data["id"])
        self.assertEqual(task.status, AnalysisTask.Status.SUCCEEDED)
        self.assertIsNone(task.result["model"])
        self.model.assert_not_called()
        return task

    def test_summary_requires_matching_release_and_loopback(self):
        for url in ("", "https://127.0.0.1:8097", "http://10.0.0.1:8097",
                    "http://localhost:8097", "http://127.0.0.1:8097/path", "http://user@127.0.0.1:8097"):
            with self.subTest(url=url), override_settings(CASE_VECTOR_BASE_URL=url):
                self.assertFalse(self.client.get(reverse("case-corpus-summary")).data["vectorRetrievalAvailable"])
        self.connection.assert_not_called()
        self.http.getresponse.side_effect = [reply(self.health), reply({**self.health, "releaseVersion": "old"})]
        self.assertTrue(self.client.get(reverse("case-corpus-summary")).data["vectorRetrievalAvailable"])
        self.assertFalse(self.client.get(reverse("case-corpus-summary")).data["vectorRetrievalAvailable"])
        self.http.request.assert_called_with("GET", "/health")

    def test_opt_out_strict_and_unauthenticated_make_no_sidecar_request(self):
        self.row("positive", "主诉：咳嗽伴咳痰。")
        self.row("negative", "主诉：咳嗽，否认咳痰。")
        plain = self.task()
        self.assertNotIn("vectorRetrieval", plain.result["evidence"]["caseCorpus"])
        question = "检索咳嗽伴咳痰的肺系医案，查看症状、证型与方药原文依据。"
        baseline = self.task(question=question).result["evidence"]
        strict = self.task(question=question, useVector=True).result["evidence"]
        self.assertEqual(strict["cases"], baseline["cases"])
        self.assertEqual([case["title"] for case in strict["cases"]], ["positive"])
        self.assertEqual(strict["caseCorpus"]["vectorRetrieval"], {"status": "not_needed"})
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post(reverse("research-assistant"), {
            "question": self.question, "entityIds": [], "useVector": True,
        }, format="json").status_code, 401)
        self.connection.assert_not_called()

    def test_paraphrase_adds_scoped_candidates_and_pages_never_requery(self):
        literal = [self.row(f"k{i}", self.question) for i in range(7)]
        semantic = [self.row(f"v{i}", "主诉：活动后气短。") for i in range(5)]
        unrelated = self.row("foreign", "活动后气短", "stroke")
        old = RagCorpusRelease.objects.using("case_rag").create(
            name="过期", version="old", workbook_name="synthetic", checksum_sha256="c" * 64, is_active=False,
        )
        stale = self.row("old", "活动后气短", release=old)
        baseline = self.task()
        self.assertEqual(baseline.result["evidence"]["caseCorpus"]["matchedCount"], 7)
        ids = [semantic[0].pk, literal[1].pk, unrelated.pk, stale.pk, 999999, *(row.pk for row in semantic)]
        self.http.getresponse.side_effect = [reply({**self.health, "partial": True}), reply({"ids": ids})]
        task = self.task(useVector=True, caseIds=[literal[6].pk])
        self.assertEqual(self.http.request.call_count, 2)
        method, path, body, headers = self.http.request.call_args.args
        self.assertEqual((method, path, headers), ("POST", "/search", {"Content-Type": "application/json"}))
        self.assertEqual(json.loads(body), {"query": self.question, "limit": 20, **self.health})
        saved = task.result["evidence"]
        self.assertEqual(saved["cases"][0]["id"], literal[6].pk)
        self.assertTrue(any(row.get("vectorOnly") for row in saved["cases"]))
        self.assertEqual(saved["caseCorpus"]["vectorRetrieval"], {"status": "applied", "addedCount": 5, "partial": True})
        self.assertEqual(saved["caseCorpus"]["matchedCount"], 12)
        bounded, _ = _bounded_model_evidence(self.question, saved)
        self.assertNotIn("vectorCandidateIds", bounded["caseCorpus"])
        url = reverse("research-assistant-cases", args=[task.pk])
        self.http.getresponse.side_effect = AssertionError("Paging must not search again")
        pages = [self.client.get(url, {"page": i}).data for i in (1, 2, 3)]
        self.assertEqual(pages[0]["results"], saved["cases"])
        self.assertEqual(pages[1], self.client.get(url, {"page": 2}).data)
        self.assertTrue(all(page["count"] == 12 and len(page["results"]) == 4 for page in pages))
        rows = [row for page in pages for row in page["results"]]
        self.assertCountEqual([row["id"] for row in rows], [row.pk for row in literal + semantic])
        self.assertCountEqual([row["id"] for row in rows if row.get("vectorOnly")], [row.pk for row in semantic])
        self.release.checksum_sha256 = "f" * 64
        self.release.save(using="case_rag")
        self.assertEqual(self.client.get(url, {"page": 2}).status_code, 409)
        self.client.force_authenticate(get_user_model().objects.create_user(username="vector-other"))
        self.assertEqual(self.client.get(url, {"page": 2}).status_code, 404)
        self.assertEqual(self.http.request.call_count, 2)

    def test_wrong_version_redirect_timeout_and_malformed_responses_keep_keyword_results(self):
        self.row("original", self.question)
        baseline = self.task().result["evidence"]
        for bad in (TimeoutError(), reply({}, 302), reply({}, 409), reply(b"x" * 4097),
                    reply({"ids": [True]}), reply({"ids": [1] * 21}), reply({"ids": ["not-an-id"]})):
            self.http.getresponse.side_effect = [reply(self.health), bad]
            result = self.task(useVector=True).result["evidence"]
            self.assertEqual(result["caseCorpus"].pop("vectorRetrieval"), {"status": "unavailable"})
            self.assertEqual(result, baseline)
        self.http.request.reset_mock()
        self.http.getresponse.side_effect = [reply({**self.health, "releaseChecksum": "f" * 64})]
        self.assertEqual(self.task(useVector=True).result["evidence"]["caseCorpus"]["vectorRetrieval"],
                         {"status": "unavailable"})
        self.http.request.assert_called_once_with("GET", "/health")

    @patch("apps.core.services.query_rewrite.rewrite_query_terms")
    def test_rewrite_and_vector_union_deduplicates_and_freezes(self, rewrite):
        rewrite.return_value = {"status": "applied", "terms": ["气短"]}
        rows = [self.row(f"mixed-{i}", text, "fibrosis_test") for i, text in enumerate(
            [self.question] * 3 + ["活动后气短"] * 4 + ["步行后呼吸困难"] * 2
        )]
        self.http.getresponse.side_effect = [reply(self.health), reply({"ids": [r.pk for r in rows[5:]]})]
        task = self.task(useVector=True, rewriteQuery=True, caseCategory="fibrosis_test")
        self.assertEqual(task.result["evidence"]["caseCorpus"]["vectorRetrieval"]["addedCount"], 2)
        url = reverse("research-assistant-cases", args=[task.pk])
        pages = [self.client.get(url, {"page": page}).data for page in (1, 2, 3)]
        self.assertCountEqual([r["id"] for p in pages for r in p["results"]], [r.pk for r in rows])
        self.assertTrue(all(p["count"] == 9 for p in pages))
        rewrite.assert_called_once()
        self.assertEqual(self.http.request.call_count, 2)
