import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase
from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.case_rag import visit_matching
from apps.case_rag.services import CaseCorpusUnavailable, assistant_case_page, build_case_snapshot, query_terms
from apps.case_rag.management.commands.import_case_rag import _make_document
from apps.case_rag.management.commands.extend_case_rag import make_general_document
from django.core.management import call_command
from django.core.management.base import CommandError
from apps.case_rag.services import active_release, serialize_document
from apps.core.models import AnalysisTask, MedicalCase
from apps.core.services.case_analysis import case_input_sha256, run_case_analysis
from apps.core.services.research_assistant import _validated_model_text, build_evidence_snapshot, run_research_assistant
from django.test import override_settings


class CaseCorpusTests(APITestCase):
    databases = {"default", "case_rag"}

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="case-library-test", password="test-password")
        self.release = RagCorpusRelease.objects.using("case_rag").create(
            name="合成测试医案集", version="test-v1", workbook_name="test.xlsx", checksum_sha256="a" * 64,
            record_count=len(CaseCorpusDocument.Category.choices),
        )
        self.documents = []
        for category, label in CaseCorpusDocument.Category.choices:
            self.documents.append(self.make_document(category, category, f"{label} 合成医案", f"{label} 咳嗽 舌红"))

    def make_document(self, key, category="pulmonary", title="合成医案", text="咳嗽"):
        return CaseCorpusDocument.objects.using("case_rag").create(
            release=self.release, source_record_id=key, source_sheet=category,
            category=category, title=title, original_text=text, search_text=text,
            structured_data={"主诉": text, "舌象": "舌红"}, source_reference="合成出处",
            extraction_status="合成测试，待核验", content_sha256="b" * 64,
        )

    def authenticate(self):
        self.client.force_authenticate(self.user)

    def test_library_requires_login_and_is_read_only(self):
        self.assertEqual(self.client.get(reverse("case-corpus-list")).status_code, 401)
        self.assertEqual(self.client.get(reverse("case-corpus-detail", args=[self.documents[0].pk])).status_code, 401)
        self.authenticate()
        self.assertEqual(self.client.post(reverse("case-corpus-list"), {}, format="json").status_code, 405)
        self.assertEqual(self.client.delete(reverse("case-corpus-detail", args=[self.documents[0].pk])).status_code, 405)

    def test_list_counts_categories_and_has_bounded_page(self):
        self.authenticate()
        response = self.client.get(reverse("case-corpus-list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], len(CaseCorpusDocument.Category.choices))
        self.assertEqual(sum(row["count"] for row in response.data["summary"]["categories"]), len(CaseCorpusDocument.Category.choices))
        self.assertNotIn("originalText", response.data["results"][0])
        self.assertNotIn("search_text", response.data["results"][0])

    def test_category_and_query_filter_and_empty_page(self):
        self.authenticate()
        # The category label is 脑系. Put the query in the record independently of that label.
        self.make_document("stroke-hit", "stroke", text="中风")
        self.make_document("other-hit", "general", text="中风")
        response = self.client.get(reverse("case-corpus-list"), {"category": "stroke", "q": "中风"})
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["category"], "stroke")
        response = self.client.get(reverse("case-corpus-list"), {"page": 2})
        self.assertEqual(response.data["results"], [])
        for params in ({"page": 0}, {"category": "invented"}, {"q": "x" * 161}):
            self.assertEqual(self.client.get(reverse("case-corpus-list"), params).status_code, 400)

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    def test_general_cases_support_strict_scope_and_automatic_disease_recall(self, enqueue):
        self.authenticate()
        general = self.documents[-1]
        response = self.client.get(reverse("case-corpus-list"), {"category": "general"})
        self.assertEqual([row["id"] for row in response.data["results"]], [general.pk])
        snapshot = build_case_snapshot("咳嗽 咳痰")
        self.assertIn(general.pk, [row["id"] for row in snapshot["documents"]])
        response = self.client.post(reverse("research-assistant"), {"question": "咳嗽", "entityIds": [], "caseCategory": "general"}, format="json")
        self.assertEqual(response.status_code, 202)
        frozen = AnalysisTask.objects.get(pk=response.data["id"]).input_parameters["evidenceSnapshot"]
        self.assertEqual([row["category"] for row in frozen["cases"]], ["general"])

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    def test_assistant_accepts_fibrosis_scope_and_keeps_it_strict(self, enqueue):
        self.authenticate()
        self.make_document("other", "pulmonary", text="肺纤维化 咳嗽")
        response = self.client.post(reverse("research-assistant"), {
            "question": "咳嗽", "entityIds": [], "caseCategory": "fibrosis_test",
        }, format="json")
        self.assertEqual(response.status_code, 202)
        params = AnalysisTask.objects.get(pk=response.data["id"]).input_parameters
        self.assertEqual(params["caseCategory"], "fibrosis_test")
        self.assertEqual([d["category"] for d in params["evidenceSnapshot"]["cases"]], ["fibrosis_test"])
        self.assertFalse(params["useModel"])
        enqueue.assert_called_once()
        invalid = self.client.post(reverse("research-assistant"), {
            "question": "咳嗽", "entityIds": [], "caseCategory": "invented",
        }, format="json")
        self.assertEqual(invalid.status_code, 400)
        enqueue.assert_called_once()

    def test_fibrosis_auto_scope_ignores_shared_import_prefix_and_respects_explicit_choice(self):
        target = self.make_document("follow-up", "fibrosis_test", text="二诊 干咳 气短")
        other = self.make_document("ordinary", "pulmonary", text="肺纤维化 干咳 气短")
        self.make_document("different", "fibrosis_test", text="二诊 口干")
        CaseCorpusDocument.objects.using("case_rag").filter(category="fibrosis_test").update(
            search_text="肺纤维化 间质性肺病")
        for question in ("肺纤维化 干咳", "肺间质纤维化 气短", "IPF 干咳"):
            snapshot = build_case_snapshot(question)
            self.assertEqual(snapshot["matchedCount"], 1)
            self.assertEqual([doc["id"] for doc in snapshot["documents"]], [target.pk])
        self.assertEqual(build_case_snapshot("肺纤维化 罕见词甲")["matchedCount"], 0)
        self.assertEqual(build_case_snapshot("肺纤维化 干咳无效关键词")["matchedCount"], 0)
        self.assertEqual(build_case_snapshot("肺纤维化 “干咳无效关键词”")["matchedCount"], 0)
        self.assertEqual(build_case_snapshot("肺纤维化医案")["matchedCount"], 3)
        self.assertEqual(build_case_snapshot("肺纤维化 干咳", category="pulmonary")["documents"][0]["id"], other.pk)
        self.assertIn("fibrosis_test", {d["category"] for d in build_case_snapshot("咳嗽")["documents"]})
        pinned = build_case_snapshot("肺纤维化 干咳", [other.pk])
        self.assertTrue(pinned["documents"][0]["selected"])
        self.assertEqual(pinned["documents"][1]["id"], target.pk)

    def test_fibrosis_keywords_must_coexist_in_one_visit_for_an_explicit_list(self):
        target = self.make_document("both", "fibrosis_test", text="干咳，活动后气短")
        self.make_document("first", "fibrosis_test", text="干咳")
        self.make_document("second", "fibrosis_test", text="气短")
        for question in ("肺纤维化医案中，干咳、气短的记录有哪些？", "肺纤维化 干咳 气短"):
            snapshot = build_case_snapshot(question)
            self.assertEqual(snapshot["matchedCount"], 1)
            self.assertEqual(snapshot["documents"][0]["id"], target.pk)
        self.assertEqual(build_case_snapshot("肺纤维化 干咳或气短")["matchedCount"], 3)

    def test_auto_fibrosis_retrieval_in_older_release(self):
        CaseCorpusDocument.objects.using("case_rag").filter(category="fibrosis_test").delete()
        target = self.make_document("old", "pulmonary", text="肺纤维化")
        self.assertEqual(build_case_snapshot("肺纤维化")["documents"][0]["id"], target.pk)

    def test_detail_returns_original_and_provenance_without_private_cases(self):
        self.authenticate()
        private = MedicalCase.objects.create(owner=self.user, title="PRIVATE-ONLY", deidentified_text="私有医案标记")
        response = self.client.get(reverse("case-corpus-detail", args=[self.documents[0].pk]))
        self.assertEqual(response.data["originalText"], self.documents[0].original_text)
        self.assertEqual(response.data["sourceVersion"], "test-v1")
        self.assertEqual(response.data["contentSha256"], "b" * 64)
        self.assertNotIn(private.deidentified_text, json.dumps(response.data, ensure_ascii=False))

    def test_inactive_release_not_browsable_or_selectable(self):
        self.release.is_active = False
        self.release.save(using="case_rag")
        self.authenticate()
        self.assertEqual(self.client.get(reverse("case-corpus-detail", args=[self.documents[0].pk])).status_code, 404)
        self.assertFalse(self.client.get(reverse("case-corpus-list")).data["summary"]["available"])
        with self.assertRaises(CaseCorpusUnavailable):
            build_case_snapshot("咳嗽", [self.documents[0].pk])

    def test_chinese_long_query_keeps_clinical_terms(self):
        terms = query_terms("请帮我检索存在咳嗽咳痰伴有喘息表现的相关医案并整理来源")
        self.assertIn("咳嗽", terms)
        self.assertIn("咳痰", terms)
        self.assertLessEqual(len(terms), 18)

    def test_numeric_record_number_prefers_exact_identifier_over_body_text(self):
        self.authenticate()
        target = self.make_document("linglan:0001", "general", text="合成医案甲")
        self.make_document("linglan:1001", "general", text="正文出现数字 0001 的另一医案")
        for question in ("0001", "linglan:0001"):
            response = self.client.get(reverse("case-corpus-list"), {"q": question, "category": "general"})
            self.assertEqual([row["id"] for row in response.data["results"]], [target.pk])
            snapshot = build_case_snapshot(question)
            self.assertEqual([row["id"] for row in snapshot["documents"]], [target.pk])

    def test_prefilled_library_question_retrieves_its_category(self):
        record = self.make_document("pulmonary-caption", text="肺系疾病 咳嗽")
        snapshot = build_case_snapshot("请整理这份肺系疾病参考医案的症状、证型与方药记录，并注明原文依据和不确定性。")
        self.assertGreater(snapshot["matchedCount"], 0)
        self.assertIn(record.pk, [document["id"] for document in snapshot["documents"]])

    def test_rank_applies_to_all_matches_before_limit(self):
        CaseCorpusDocument.objects.using("case_rag").bulk_create([
            CaseCorpusDocument(release=self.release, source_record_id=f"early-{index:04}", source_sheet="肺系", category="pulmonary",
                               title="合成早序记录", original_text="咳嗽", search_text="咳嗽", content_sha256="c" * 64)
            for index in range(400)
        ])
        late = self.make_document("zzz-late", text="咳嗽 咳痰 喘息 哮喘")
        snapshot = build_case_snapshot("咳嗽 咳痰 喘息 哮喘")
        self.assertEqual(snapshot["documents"][0]["id"], late.pk)
        self.assertEqual(len(snapshot["documents"]), 4)
        self.assertTrue(snapshot["truncated"])

    def test_selected_record_survives_automatic_retrieval(self):
        selected = self.documents[-1]
        snapshot = build_case_snapshot("咳嗽", [selected.pk])
        self.assertEqual(snapshot["documents"][0]["id"], selected.pk)
        self.assertTrue(snapshot["documents"][0]["selected"])
        with self.assertRaises(CaseCorpusUnavailable):
            build_case_snapshot("咳嗽", [999999])

    STRICT_QUESTION = "检索咳嗽伴咳痰的肺系医案，查看症状、证型与方药原文依据。"

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    @patch("apps.core.services.query_rewrite.rewrite_query_terms")
    def test_assistant_same_visit_filters_before_paging_and_preserves_sources(self, rewrite, enqueue):
        self.authenticate()
        bad = []
        for i, text in enumerate((
            "主诉：咳嗽，无咳痰。", "否认咳嗽，咳痰。", "患者咳嗽伴咳痰（－）。", "主诉：咳嗽，疑似咳痰。",
            "初诊：咳嗽。\n二诊：咳痰。", "患者咳嗽。另案患者咳痰。", "主诉：咳嗽。\n既往史：咳痰。",
            "患者咳嗽，母亲有咳痰。", "家属有咳嗽伴咳痰。", "肺系疾病患者常见咳嗽伴咳痰。",
            "处方：咳嗽伴咳痰。", "咳嗽。\n咳痰。", "主诉：咳嗽伴咳痰，否认咳痰。",
            "症状：是否咳嗽、咳痰。", "主诉：本病表现为咳嗽伴咳痰。", "主诉：咳嗽。次日诉咳痰。",
            "主诉：咳嗽伴咳痰者可服药。", "主诉：家中有人咳嗽伴咳痰。", "主诉：咳嗽\n主诉：咳痰",
        )):
            bad.append(self.make_document(f"early-{i:02}", text=text))
        outside = self.make_document("outside", "general", text="主诉：咳嗽伴咳痰。")
        misleading = self.make_document("tags-only", text="主诉：仅咳嗽。")
        misleading.search_text = "标签：咳嗽、咳痰"
        misleading.structured_data = {"主诉": "咳嗽、咳痰"}
        misleading.save(using="case_rag")
        hits = [self.make_document(f"strict-{i}", text="主诉：咳嗽伴咳痰，无发热。") for i in range(8)]
        hits.append(self.make_document("strict-alias", text="患者咳嗽，咳白痰。"))
        visit = self.make_document("strict-visit", "fibrosis_test", text="诊次：二诊\n主诉：咳嗽\n现病史：仍有咳痰。")
        visit.structured_data = {"诊次": "二诊", "主诉": "咳嗽", "现病史": "仍有咳痰。"}
        visit.save(using="case_rag")
        hits.append(visit)
        response = self.client.post(reverse("research-assistant"), {
            "question": self.STRICT_QUESTION, "entityIds": [], "rewriteQuery": True,
            "caseIds": [bad[0].pk, outside.pk, hits[6].pk],
        }, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        task = AnalysisTask.objects.get(pk=response.data["id"])
        saved = task.input_parameters["evidenceSnapshot"]
        corpus = saved["caseCorpus"]
        policy = corpus["matchPolicy"]
        self.assertEqual(policy["mode"], "same_visit")
        self.assertEqual(policy["requiredTerms"], ["咳嗽", "咳痰"])
        self.assertEqual(policy["categories"], ["pulmonary", "fibrosis_test"])
        self.assertEqual(policy["excludedSelectedCount"], 2)
        self.assertGreater(policy["candidateCount"], 10)
        self.assertEqual((corpus["matchedCount"], corpus["browsableCount"]), (10, 10))
        self.assertEqual(saved["cases"][0]["id"], hits[6].pk)
        self.assertTrue(saved["cases"][0]["selected"])
        self.assertNotIn("证型", saved["cases"][0]["clinicalFeatures"])
        task.status = AnalysisTask.Status.SUCCEEDED
        task.result = run_research_assistant(task)
        task.save(update_fields=["status", "result"])
        url = reverse("research-assistant-cases", args=[task.pk])
        with patch("apps.case_rag.visit_matching.plan", side_effect=AssertionError("Do not re-plan a saved query")):
            pages = [self.client.get(url, {"page": number}).data for number in (1, 2, 3, 4)]
            self.assertEqual(pages[1], self.client.get(url, {"page": 2}).data)
        self.assertEqual(pages[0]["results"], saved["cases"])
        self.assertEqual([len(page["results"]) for page in pages], [4, 4, 2, 0])
        self.assertTrue(all(page["count"] == 10 for page in pages))
        records = [record for page in pages for record in page["results"]]
        self.assertCountEqual([row["id"] for row in records], [row.pk for row in hits])
        for row in records:
            self.assertEqual([proof["term"] for proof in row["matchEvidence"]], ["咳嗽", "咳痰"])
            self.assertTrue(all(proof["quote"] in row["originalExcerpt"] for proof in row["matchEvidence"]))
            self.assertNotIn("originalText", row)
        self.assertEqual(build_case_snapshot(self.STRICT_QUESTION, category="pulmonary", assistant=True)["matchedCount"], 9)
        enqueue.assert_called_once()
        rewrite.assert_not_called()

    def test_explicit_visit_headings_and_literal_symptom_variants(self):
        examples = [
            ("pulmonary", "肺系｜初诊主诉：白天咳嗽，晨起咯白痰。"),
            ("fibrosis_test", "肺纤维化专题｜复诊症状：咳嗽持续，伴咳痰；方剂未录。"),
            ("pulmonary", "肺系|二诊主诉：咳嗽伴咯黄痰。"),
            ("stroke", "中风｜初诊主诉：一侧手脚无力，嘴角歪斜。"),
            ("stomach", "脾胃系｜初诊症状：胃脘作痛，伴反酸。"),
        ]
        hits = [self.make_document(f"label-{index}", category, text=text)
                for index, (category, text) in enumerate(examples)]
        for index, text in enumerate((
            "肺系｜初诊主诉：咳嗽，痰白。", "肺系｜复诊症状：咳嗽，否认咯黄痰。",
            "陪诊人｜初诊主诉：咳嗽，咯白痰。", "肺系｜初诊主诉：咳嗽。二诊症状：咯白痰。",
            "肺系｜初诊主诉：嗓子发痒，晨起有痰。", "肺系｜既往史：咳嗽伴咳痰。",
        )):
            self.make_document(f"nonmatch-{index}", text=text)
        for question, expected in (
            (self.STRICT_QUESTION, hits[:3]),
            ("在中风医案里找同一次同时出现一侧手脚无力和嘴角歪斜的记录。", hits[3:4]),
            ("找脾胃系医案中同一诊次同时有胃痛和反酸的记录。", hits[4:]),
        ):
            with self.subTest(question=question):
                snap = build_case_snapshot(question, assistant=True)
                self.assertEqual(snap["matchPolicy"]["mode"], "same_visit")
                self.assertCountEqual([row["id"] for row in snap["documents"]], [row.pk for row in expected])
                for row in snap["documents"]:
                    self.assertTrue(all(item["quote"] in row["originalExcerpt"] for item in row["matchEvidence"]))

    def test_strict_requests_generalise_without_requiring_unreported_evidence_fields(self):
        stroke = self.make_document("stroke-pair", "stroke", text="主诉：偏瘫，伴有失语。")
        self.make_document("stroke-neg", "stroke", text="主诉：偏瘫，无失语。")
        stomach = self.make_document("stomach-pair", "stomach", text="")
        stomach.structured_data = {"中医信息采集-主诉": "胃痛", "中医信息采集-刻下症": "反酸"}
        stomach.search_text = "胃痛\n反酸"
        stomach.save(using="case_rag")
        self.make_document("stomach-other", "stomach", text="现病史：其母胃痛伴反酸。")
        lung = self.make_document("lung-pair", text="患者干咳，活动后气短。")
        for question, target in (
            ("查找同时出现偏瘫、失语的中风医案", stroke),
            ("检索偏瘫伴有失语的脑系病例，列出方药原文。", stroke),
            ("胃痛伴反酸的脾胃系医案", stomach),
            ("同一诊次同时出现“干咳”和“气短”", lung),
            ("同诊次同时出现干咳和气短", lung),
            ("干咳和气短在同一诊次出现", lung),
            ("同一诊次同时出现干咳和气短并摘录原文", lung),
            ("查一下中风里既有偏瘫又有失语的医案", stroke),
        ):
            with self.subTest(question=question):
                snap = build_case_snapshot(question, assistant=True)
                self.assertEqual(snap["matchPolicy"]["mode"], "same_visit")
                self.assertEqual([row["id"] for row in snap["documents"]], [target.pk])
                self.assertEqual(len(snap["documents"][0]["matchEvidence"]), 2)

    def test_equivalent_same_visit_requests_preserve_terms_scope_and_verbatim_proof(self):
        hit = self.make_document("pair", "fibrosis_test", text="主诉：干咳，活动后气短。")
        self.make_document("denied", "fibrosis_test", text="主诉：干咳，无气短。")
        self.make_document("split", "fibrosis_test", text="初诊：干咳。二诊：气短。")
        self.make_document("other", "pulmonary", text=hit.original_text)
        for question in (
            "肺纤维化医案中，同一诊次同时出现“干咳”和“气短”的记录有哪些？请摘录一条原文依据。",
            "请从肺纤维化医案中摘录同时包含“干咳”和“气短”的原句。",
            "肺纤维化医案中，哪些诊次同时出现“干咳”和“气短”？请摘录原句。",
            "查一下肺纤维化里既干咳又气短的医案",
            "IPF里有哪些干咳伴气短的医案？",
            "请列出肺纤维化医案中同时出现干咳和气短的原句",
            "肺纤维化里有干咳、气短的病例吗？",
            "特发性肺纤维化中，干咳伴气短的有哪些？",
            "肺纤维化里有没有干咳和气短同时出现的病例？",
            "肺纤维化里干咳和气短都有的医案有哪些？",
            "肺纤维化医案中有干咳和气短的有哪些？",
            "肺纤维化病人既有干咳，又有气短的记录。",
            "帮我找下肺纤维化里又干咳又气短的病例",
            "肺纤维化中，干咳伴气短的记录有哪些？请摘录其中一诊的原文依据。",
            "肺纤维化，干咳伴气短的有哪些",
            "肺间质纤维化医案中，请摘录同时包含干咳和气短的原句。",
            "哪些肺纤维化医案同一诊次有干咳与气短？",
            "肺纤维化医案中，哪些诊次同时有干咳和气短？",
            "肺纤维化，既有干咳又有气短的有哪些？请分别摘录原文或出处。",
        ):
            with self.subTest(question=question):
                snap = build_case_snapshot(question, assistant=True)
                policy = snap["matchPolicy"]
                self.assertEqual(policy["mode"], "same_visit")
                self.assertEqual(policy["requiredTerms"], ["干咳", "气短"])
                self.assertEqual(policy["categories"], ["fibrosis_test"])
                self.assertEqual((policy["candidateCount"], snap["matchedCount"]), (3, 1))
                self.assertEqual([row["id"] for row in snap["documents"]], [hit.pk])
                self.assertEqual(snap["documents"][0]["matchEvidence"], [
                    {"term": term, "quote": "干咳，活动后气短"} for term in ("干咳", "气短")
                ])

    @patch("apps.core.services.research_assistant._validated_model_text")
    @patch("apps.core.services.query_rewrite.rewrite_query_terms")
    def test_sentence_lookup_only_uses_one_positive_literal_source_and_never_calls_model(self, rewrite, model):
        good = [
            self.make_document(f"sentence-{i}", category="fibrosis_test", text="主诉：干咳伴气短。")
            for i in range(6)
        ]
        for i, text in enumerate((
            "主诉：干咳。气短。", "主诉：干咳？气短。",
            "主诉：干咳。\n主要症状体征：气短。",
            "主诉：干咳，否认气短。",
            "主诉：家属干咳伴气短。", "初诊：干咳。\n复诊：气短。",
        )):
            self.make_document(f"sentence-negative-{i}", category="fibrosis_test", text=text)
        self.make_document("sentence-other-scope", category="stomach", text="主诉：干咳伴气短。")
        query = "请核对肺纤维化医案，哪一条原句中同时出现了“干咳”和“气短”？"
        evidence, _ = build_evidence_snapshot([], query, rewrite_query=True, use_vector=True)
        self.assertIs(evidence["caseCorpus"]["matchPolicy"]["sameSentence"], True)
        task = AnalysisTask(input_parameters={"question": query, "evidenceSnapshot": evidence, "useModel": True})
        result = run_research_assistant(task)
        self.assertEqual(result["answer"], "干咳伴气短")
        self.assertEqual(result["verificationReason"], "same_sentence")
        self.assertEqual(result["citations"], [evidence["cases"][0]["refId"]])
        self.assertIsNone(result["model"])
        p2 = assistant_case_page(task.input_parameters, 2)
        self.assertEqual(p2["count"], 6)
        records = evidence["cases"] + p2["results"]
        self.assertEqual({row["id"] for row in records}, {doc.pk for doc in good})
        self.assertTrue(all({p["quote"] for p in row["matchEvidence"]} == {"干咳伴气短"} for row in records))
        rewrite.assert_not_called()
        model.assert_not_called()

    def test_same_sentence_rejects_synonyms_and_does_not_relax_same_visit(self):
        self.make_document("split-sentence", text="主诉：咳嗽。\n主要症状体征：咯痰。")
        self.make_document("alias-sentence", text="主诉：咳嗽伴咯痰。")
        sentence = build_case_snapshot("肺系医案，同一句原文中同时包含“咳嗽”和“咳痰”", assistant=True)
        self.assertIs(sentence["matchPolicy"]["sameSentence"], True)
        self.assertEqual(sentence["matchedCount"], 0)
        empty = AnalysisTask(input_parameters={
            "question": "肺系医案，同一句原文中同时包含“咳嗽”和“咳痰”", "useModel": True,
            "evidenceSnapshot": {"caseCorpus": sentence, "cases": []},
        })
        result = run_research_assistant(empty)
        self.assertEqual(result["answer"], "")
        self.assertIsNone(result["model"])
        self.assertTrue(result["uncertainties"])
        visit = build_case_snapshot("请核对肺系医案，同一诊次同时出现了“咳嗽”和“咳痰”", assistant=True)
        self.assertEqual(visit["matchPolicy"]["mode"], "same_visit")
        self.assertNotIn("sameSentence", visit["matchPolicy"])
        self.assertEqual(visit["matchedCount"], 2)

    def test_sentence_question_never_drops_extra_constraints(self):
        for question in (
            "肺纤维化同一句原文中同时包含“干咳”和“气短”。仅限复诊。",
            "请核对肺纤维化医案，哪一条原句中同时出现了“干咳”或“气短”？",
            "肺纤维化同一句原文中同时包含“干咳”和“气短”，另需胸痛",
            "同一句原文中是不是干咳和气短",
        ):
            with self.subTest(question=question):
                snap = build_case_snapshot(question, assistant=True)
                self.assertEqual(snap["matchPolicy"]["mode"], "needs_clarification")
                self.assertFalse(snap["documents"])

    def test_plain_language_structural_variations_keep_the_same_conditions(self):
        for category, label, a, b in (
            ("stroke", "脑卒中", "头晕", "乏力"), ("stomach", "脾胃系", "反酸", "腹胀"),
            ("pharyngitis", "咽炎", "咽干", "声嘶"), ("general", "综合医案", "耳鸣", "头晕"),
        ):
            for sentence, question in (
                (False, f"{label}里有没有一回看病既说“{a}”又说“{b}”的？"),
                (False, f"{label}医案，同一次门诊“{a}”且“{b}”的有哪些？"),
                (True, f"帮我核对{label}医案，同一句原文里同时记录“{a}”与“{b}”。"),
                (True, f"在{label}医案里找一下，“{a}”跟“{b}”写在同一句里的原文。"),
                (True, f"{label}医案，哪句原文把“{a}”和“{b}”写在一起？"),
            ):
                with self.subTest(question=question):
                    policy = visit_matching.plan(question, "", None)
                    self.assertEqual(policy["mode"], "same_visit")
                    self.assertEqual(bool(policy.get("sameSentence")), sentence)
                    self.assertEqual(policy["requiredTerms"], [a, b])
                    self.assertEqual(policy["categories"], [category])

    @patch("apps.core.services.research_assistant._validated_model_text")
    def test_unsupported_medication_filter_is_not_dropped_or_treated_as_a_symptom(self, model):
        self.make_document("drug-demonstration", text="主诉：咳嗽伴咳痰。\\n处方：陈皮。")
        scope = "肺系医案，同一诊次同时出现“咳嗽”和“咳痰”"
        for question in (
            scope + "，请查看出处。处方含黄芪。",
            scope + "，请查看出处。只选用过陈皮的记录。",
            scope + "，以用过陈皮为前提。",
            "肺系医案，同一张处方同时有“陈皮”和“麦冬”。",
            "肺系医案，哪条处方原文中同时写了“陈皮”和“麦冬”？",
        ):
            with self.subTest(question=question):
                task, _ = self._assistant_page_task(question)
                evidence = task.input_parameters["evidenceSnapshot"]
                policy = evidence["caseCorpus"]["matchPolicy"]
                self.assertEqual(policy["mode"], "needs_clarification")
                self.assertEqual(policy["clarificationReason"], "unsupported_medication_filter")
                self.assertFalse(evidence["cases"])
                self.assertIn("不能核验", run_research_assistant(task)["uncertainties"][0])
        for suffix in ("，只看原文依据。", "，查看症状、证型与方药原文依据。"):
            result = build_case_snapshot(scope + suffix, assistant=True)
            self.assertEqual(result["matchedCount"], 1)
        model.assert_not_called()

    def test_new_source_guard_excludes_other_people_and_temporal_mentions_only_in_new_tasks(self):
        phrases = (
            "主诉：两天前有咳嗽，今日气短。", "主诉：干咳，两天后气短。",
            "主诉：病友干咳，患者气短。", "主诉：上回干咳，这次气短。",
        )
        paired = ["干咳", "气短"]
        for index, text in enumerate(phrases):
            with self.subTest(text=text):
                terms = ["咳嗽", "气短"] if index == 0 else paired
                self.assertTrue(visit_matching.verify(text, {}, terms))
                self.assertFalse(visit_matching.verify(text, {}, terms, source_guard=1))
                self.assertFalse(visit_matching.verify(text, {}, terms, same_sentence=True, source_guard=1))

        for i in range(6):
            self.make_document(f"guard-{i}", text="主诉：干咳、气短。" if i < 5 else phrases[-1])
        question = "肺系医案，同一诊次有干咳和气短。"
        original_plan = visit_matching.plan
        def legacy(*args):
            result = original_plan(*args)
            result.pop("sourceGuard", None)
            return result
        with patch("apps.case_rag.visit_matching.plan", side_effect=legacy):
            old = build_case_snapshot(question, assistant=True)
        current = build_case_snapshot(question, assistant=True)
        self.assertEqual((old["matchedCount"], current["matchedCount"]), (6, 5))
        saved = {"question": question, "evidenceSnapshot": {
            "cases": old.pop("documents"), "caseCorpus": old,
        }}
        self.assertEqual(assistant_case_page(saved, 2)["count"], 6)

    @patch("apps.core.services.research_assistant._validated_model_text")
    @patch("apps.core.services.query_rewrite.rewrite_query_terms")
    @patch("apps.case_rag.vector_search.search")
    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    def test_confirmation_preserves_query_scope_and_only_matches_explicit_current_evidence(self, enqueue, vector, rewrite, model):
        absence = [
            self.make_document(f"absence-{i}", text="主诉：仍有咳嗽，否认咳痰。")
            for i in range(6)
        ]
        present = self.make_document("affirmative", text="主诉：有咳嗽、有咳痰。")
        for i, text in enumerate((
            "主诉：咳嗽，不详是否咳痰。", "主诉：咳嗽，未提及咳痰。", "主诉：咳嗽，没问咳痰。",
            "主诉：咳嗽，患者家属否认咳痰。", "主诉：咳嗽，既往否认咳痰。",
            "初诊：有咳嗽。\n复诊：否认咳痰。", "主诉：咳嗽，否认咳痰？",
            "主诉：咳嗽，否认咳痰；现病史：有咳痰。",
            "主诉：无咳嗽，咳痰。", "主诉：有咳嗽、咳痰，否认发热。",
        )):
            self.make_document(f"polarity-reject-{i}", text=text)
        self.make_document("wrong-category", category="stomach", text="主诉：仍有咳嗽，否认咳痰。")
        question = "肺系医案，同一诊次“咳嗽”且是否有“咳痰”？"
        self.authenticate()
        payload = {"question": question, "entityIds": [], "caseCategory": "pulmonary"}
        url = reverse("research-assistant")
        first = self.client.post(url, {**payload, "rewriteQuery": True, "useVector": True}, format="json")
        self.assertEqual(first.status_code, 202)
        original = AnalysisTask.objects.get(pk=first.data["id"])
        offered = original.input_parameters["evidenceSnapshot"]
        self.assertEqual(offered["cases"], [])
        self.assertEqual(offered["caseCorpus"]["matchedCount"], 0)
        self.assertEqual(offered["caseCorpus"]["matchPolicy"]["clarification"], {
            "version": 1, "term": "咳痰", "positiveTerms": ["咳嗽"], "categories": ["pulmonary"],
        })
        original.status = AnalysisTask.Status.SUCCEEDED
        original.save(update_fields=["status"])
        confirm = {**payload, "confirmationTaskId": original.pk, "confirmationChoice": "absent"}
        for bad in ({**confirm, "question": "是否有“发热”？"},
                    {**confirm, "caseCategory": "stomach"},
                    {**confirm, "useVector": True},
                    {**payload, "confirmationChoice": "absent"}):
            self.assertEqual(self.client.post(url, bad, format="json").status_code, 400)
        found = self.client.post(url, confirm, format="json")
        self.assertEqual(found.status_code, 202)
        saved = AnalysisTask.objects.get(pk=found.data["id"])
        params = saved.input_parameters
        self.assertEqual(params["question"], question)
        self.assertEqual(params["confirmationChoice"], "absent")
        self.assertFalse(params["useModel"])
        snapshot = params["evidenceSnapshot"]
        rows = snapshot["cases"] + assistant_case_page(params, 2)["results"]
        self.assertEqual(snapshot["caseCorpus"]["matchedCount"], 6)
        self.assertEqual({row["id"] for row in rows}, {doc.pk for doc in absence})
        self.assertTrue(all(row["matchEvidence"][-1] == {
            "term": "咳痰", "polarity": "absent", "quote": "否认咳痰",
        } for row in rows))
        self.assertIsNone(run_research_assistant(saved)["model"])
        yes = self.client.post(url, {**confirm, "confirmationChoice": "present"}, format="json")
        self.assertEqual(yes.status_code, 202)
        yes_task = AnalysisTask.objects.get(pk=yes.data["id"])
        self.assertEqual(yes_task.input_parameters["evidenceSnapshot"]["cases"][0]["id"], present.pk)
        intruder = get_user_model().objects.create_user(username="other-polarity-user")
        self.client.force_authenticate(intruder)
        self.assertEqual(self.client.post(url, confirm, format="json").status_code, 400)
        self.authenticate()
        original.input_parameters["evidenceSnapshot"]["caseCorpus"]["checksumSha256"] = "x"*64
        original.save(update_fields=["input_parameters"])
        self.assertEqual(self.client.post(url, confirm, format="json").status_code, 400)
        rewrite.assert_not_called()
        vector.assert_not_called()
        model.assert_not_called()

    def test_explicit_negation_searches_without_confirmation_but_does_not_infer_absence(self):
        direct = self.make_document("explicit-denial", text="主诉：没有咳痰。")
        self.make_document("no-mention", text="主诉：干咳。")
        self.make_document("explicit-positive", text="主诉：咳痰。")
        self.make_document("other-state", text="主诉：没有白痰。")
        self.make_document("unclear", text="主诉：没有咳痰？")
        self.make_document("contradictory-synonym", text="主诉：否认咳痰。现病史：咳黄痰。")
        self.make_document("context-only", text="家属：否认咳痰。")
        match = build_case_snapshot("这次没咳痰", category="pulmonary", assistant=True)
        self.assertEqual(match["matchPolicy"]["mode"], "polarity_visit")
        self.assertEqual(match["matchPolicy"]["polarity"], "absent")
        self.assertEqual([row["id"] for row in match["documents"]], [direct.pk])
        suffix_scope = build_case_snapshot("找本次没有咳痰的肺系医案", assistant=True)
        self.assertEqual(suffix_scope["matchPolicy"]["categories"], ["pulmonary", "fibrosis_test"])
        self.assertEqual([row["id"] for row in suffix_scope["documents"]], [direct.pk])
        normal = build_case_snapshot("有没有咳痰的医案", category="pulmonary", assistant=True)
        self.assertEqual(normal["matchPolicy"]["mode"], "keyword")
        complex_case = build_case_snapshot("家属没有咳痰，患者咳嗽", assistant=True)
        self.assertEqual(complex_case["matchPolicy"]["mode"], "needs_clarification")
        self.assertFalse(complex_case["documents"])
        tail = build_case_snapshot(
            "同一诊次同时有咳嗽和气短。且没咳痰。", category="pulmonary", assistant=True,
        )
        self.assertEqual(tail["matchPolicy"]["mode"], "needs_clarification")
        self.assertFalse(tail["documents"])

    def test_same_visit_phrasing_does_not_discard_other_conditions(self):
        for question in (
            "请从中风医案中摘录同时包含偏瘫或失语的原句。",
            "查一下既干咳又不伴气短的医案",
            "肺纤维化，干咳伴气短的有哪些？仅限复诊。",
            "肺纤维化，干咳伴气短的无发热医案",
            "哪些诊次同时出现干咳和气短？请排除初诊。",
            "查一下既往干咳又气短的医案",
            "查一下既干咳又气短或胸痛的医案",
            "查一下既干咳又气短的医案。不要有发热。",
            "肺纤维化同时出现干咳和气短。还要有胸痛。",
            "肺纤维化同诊次同时出现干咳和气短。需同时发热。",
            "查一下既干咳又气短的医案。或者胸痛也行。",
        ):
            with self.subTest(question=question):
                snap = build_case_snapshot(question, assistant=True)
                self.assertEqual(snap["matchPolicy"]["mode"], "needs_clarification")
                self.assertEqual(snap["documents"], [])

    @patch("apps.core.services.research_assistant._validated_model_text")
    @patch("apps.core.services.query_rewrite.rewrite_query_terms")
    def test_unsupported_or_empty_strict_requests_never_trigger_model(self, rewrite, model):
        for question, category, mode in (
            (self.STRICT_QUESTION, "stroke", "needs_clarification"),
            ("肺纤维化咳嗽伴咳痰或胸痛", "fibrosis_test", "needs_clarification"),
            ("肺纤维化同时提到“干咳”和“气短”", "fibrosis_test", "same_visit"),
        ):
            task, _ = self._assistant_page_task(question, category, rewrite=True)
            result = run_research_assistant(task)
            self.assertEqual(result["evidence"]["caseCorpus"]["matchPolicy"]["mode"], mode)
            self.assertEqual(result["evidence"]["cases"], [])
            self.assertTrue(result["uncertainties"])
        rewrite.assert_not_called()
        model.assert_not_called()

    def test_old_keyword_snapshots_and_standalone_browsing_are_not_reinterpreted(self):
        self.authenticate()
        rows = [self.make_document(f"legacy-{i}", text="患者咳嗽，无咳痰。") for i in range(7)]
        legacy = build_case_snapshot(self.STRICT_QUESTION, category="pulmonary")
        self.assertNotIn("matchPolicy", legacy)
        evidence = {"cases": legacy.pop("documents"), "caseCorpus": legacy}
        task = AnalysisTask.objects.create(
            owner=self.user, task_type="research_assistant", status="succeeded",
            input_parameters={"question": self.STRICT_QUESTION, "caseCategory": "pulmonary", "evidenceSnapshot": evidence},
        )
        url = reverse("research-assistant-cases", args=[task.pk])
        self.assertEqual(self.client.get(url).data["results"], evidence["cases"])
        self.assertEqual(self.client.get(url, {"page": 2}).data["count"], legacy["browsableCount"])
        self.assertGreaterEqual(self.client.get(reverse("case-corpus-list"), {"q": "咳痰"}).data["count"], len(rows))
        for question in ("咳嗽或咳痰", "请整理这份肺系参考医案的症状、证型与方药记录。"):
            snap = build_case_snapshot(question, assistant=True)
            self.assertEqual(snap["matchPolicy"]["mode"], "keyword")
            self.assertTrue(snap["documents"])

    def _assistant_page_task(self, question="干咳", category="pulmonary", ids=(), *, rewrite=False):
        evidence, _ = build_evidence_snapshot([], question, list(ids), category, rewrite_query=rewrite)
        task = AnalysisTask.objects.create(
            owner=self.user, created_by=self.user, task_type=AnalysisTask.TaskType.RESEARCH_ASSISTANT,
            status=AnalysisTask.Status.SUCCEEDED, input_parameters={
                "question": question, "caseCategory": category, "caseIds": list(ids), "evidenceSnapshot": evidence,
                "useModel": True, "queryRewriteRequested": rewrite,
            }, result={"evidence": evidence, "citations": [row["refId"] for row in evidence["cases"]]},
        )
        return task, reverse("research-assistant-cases", args=[task.pk])

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    @patch("apps.core.services.research_assistant._validated_model_text")
    def test_assistant_pages_keep_selected_snapshot_and_only_load_four_more(self, model, enqueue):
        self.authenticate()
        rows = [self.make_document(f"page-{i}", text="干咳" + "合成" * 600) for i in range(9)]
        rows[4].structured_data.update({"诊次": "三诊"})
        rows[4].save(using="case_rag")
        outside = self.documents[-1]
        task, url = self._assistant_page_task(ids=[outside.pk, rows[7].pk])
        saved = task.input_parameters["evidenceSnapshot"]
        self.assertEqual(saved["caseCorpus"]["matchedCount"], 9)
        self.assertEqual(saved["caseCorpus"]["browsableCount"], 10)
        original = task.result
        # Prove page one is taken from the frozen task, not re-serialized.
        CaseCorpusDocument.objects.using("case_rag").filter(pk=outside.pk).update(title="新标题")
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data, {"page": 1, "pageSize": 4, "count": 10, "results": saved["cases"]})
        self.assertIn("no-store", first["Cache-Control"])
        with patch("apps.case_rag.services.serialize_document", wraps=serialize_document) as serialized:
            second = self.client.get(url, {"page": 2, "pageSize": 500, "question": "另一个问题", "caseCategory": "stroke"})
            self.assertEqual(serialized.call_count, 4)
        self.assertEqual(second.data, self.client.get(url, {"page": 2}).data)
        details = second.data["results"][2]
        self.assertEqual(details["visitStage"], "三诊")
        self.assertEqual(details["sourceVersion"], self.release.version)
        self.assertEqual(details["sourceChecksumSha256"], self.release.checksum_sha256)
        self.assertLessEqual(len(details["originalExcerpt"]), 1102)
        self.assertLessEqual(len(details["clinicalFeatures"]["主诉"]), 241)
        self.assertNotIn("originalText", details)
        self.assertNotIn("structuredData", details)
        third = self.client.get(url, {"page": 3}).data
        all_rows = first.data["results"] + second.data["results"] + third["results"]
        self.assertEqual([row["id"] for row in all_rows],
                         [outside.pk, rows[7].pk] + [row.pk for row in rows if row != rows[7]])
        self.assertEqual(self.client.get(url, {"page": 4}).data["results"], [])
        task.refresh_from_db()
        self.assertEqual(task.result, original)
        self.assertEqual(task.input_parameters["evidenceSnapshot"], saved)
        model.assert_not_called()
        enqueue.assert_not_called()

    def test_assistant_pages_replay_saved_rewrite_union_beyond_fusion_pool(self):
        self.authenticate()
        rows = [self.make_document(f"fusion-{i:02}", "fibrosis_test", text=text)
                for i, text in enumerate(["干咳"] * 25 + ["气短"] * 23 + ["干咳 气短"] * 3)]
        self.make_document("wrong-category", "pulmonary", text="干咳 气短")
        with patch("apps.core.services.query_rewrite.rewrite_query_terms",
                   return_value={"status": "applied", "terms": ["气短"]}) as rewrite:
            task, url = self._assistant_page_task(category="fibrosis_test", ids=[rows[2].pk], rewrite=True)
            rewrite.assert_called_once()
            rewrite.reset_mock()
            # Older snapshots did not include a combined count.
            task.input_parameters["evidenceSnapshot"]["caseCorpus"].pop("browsableCount")
            task.save(update_fields=["input_parameters"])
            pages = [self.client.get(url, {"page": page}).data for page in range(1, 14)]
            self.assertEqual(pages[1], self.client.get(url, {"page": 2}).data)
            rewrite.assert_not_called()
        self.assertEqual(pages[0]["results"], task.result["evidence"]["cases"])
        self.assertTrue(all(page["count"] == len(rows) and page["pageSize"] == 4 for page in pages))
        self.assertEqual([len(page["results"]) for page in pages], [4] * 12 + [3])
        self.assertCountEqual([row["id"] for page in pages for row in page["results"]], [row.pk for row in rows])

    def test_assistant_pages_require_succeeded_owned_task_and_valid_page(self):
        task, url = self._assistant_page_task()
        self.assertEqual(self.client.get(url).status_code, 401)
        other = get_user_model().objects.create_user(username="other-reader", is_superuser=True)
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.authenticate()
        self.assertEqual(self.client.post(url).status_code, 405)
        for page in (0, -1, "bad", "1.5"):
            self.assertEqual(self.client.get(url, {"page": page}).status_code, 400)
        self.assertEqual(self.client.get(url).data["results"], [])
        for kind, state in (("research_assistant", "queued"), ("research_assistant", "failed"), ("network", "succeeded")):
            AnalysisTask.objects.filter(pk=task.pk).update(task_type=kind, status=state)
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_assistant_pages_reject_changed_missing_or_unavailable_corpus(self):
        self.authenticate()
        task, url = self._assistant_page_task()
        for change in ({"version": "other"}, {"checksum_sha256": "c" * 64}, {"is_active": False}):
            self.release.refresh_from_db(using="case_rag")
            release = RagCorpusRelease.objects.using("case_rag").filter(pk=self.release.pk)
            release.update(**change)
            response = self.client.get(url, {"page": 2})
            self.assertEqual(response.status_code, 409)
            self.assertIn("重新检索", response.data["error"]["message"])
            self.release.save(using="case_rag")
        task.input_parameters["evidenceSnapshot"]["caseCorpus"].pop("checksumSha256")
        task.save(update_fields=["input_parameters"])
        self.assertEqual(self.client.get(url).status_code, 409)

    @patch("apps.core.tasks.run_research_assistant_task.apply_async")
    def test_assistant_empty_entity_selection_freezes_case_snapshot(self, enqueue):
        self.authenticate()
        response = self.client.post(reverse("research-assistant"), {"question": "咳嗽", "entityIds": [], "caseIds": [self.documents[0].pk]}, format="json")
        self.assertEqual(response.status_code, 202)
        task = AnalysisTask.objects.get(pk=response.data["id"])
        self.release.is_active = False
        self.release.save(using="case_rag")
        with patch("apps.core.services.research_assistant._validated_model_text") as model:
            result = run_research_assistant(task)
        model.assert_not_called()
        self.assertEqual(result["evidence"]["caseCorpus"]["version"], "test-v1")
        self.assertEqual(result["evidence"]["cases"][0]["id"], self.documents[0].pk)
        enqueue.assert_called_once()

    @override_settings(CASE_MODEL_BASE_URL="", CASE_MODEL_NAME="", CASE_MODEL_VERSION="")
    def test_unconfigured_model_does_not_create_a_false_model_task(self):
        self.authenticate()
        response = self.client.post(reverse("research-assistant"), {"question": "咳嗽", "entityIds": [], "useModel": True, "confirmModelSharing": True}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(AnalysisTask.objects.count(), 0)
        summary = self.client.get(reverse("case-corpus-summary"))
        self.assertFalse(summary.data["modelConfiguration"]["configured"])
        self.assertNotIn("baseUrl", summary.data["modelConfiguration"])

    @patch("apps.core.services.case_analysis._local_model_response")
    def test_personal_case_rag_uses_frozen_reference_and_verbatim_patient_evidence(self, model):
        case = MedicalCase.objects.create(owner=self.user, title="合成测试", deidentified_text="患者咳嗽。")
        snapshot = build_case_snapshot("咳嗽", [self.documents[0].pk])
        task = AnalysisTask.objects.create(owner=self.user, task_type="case_link", medical_case=case,
            input_parameters={"caseContentSha256": case_input_sha256(case), "caseCorpusSnapshot": snapshot})
        self.release.is_active = False
        self.release.save(using="case_rag")
        model.return_value = {"observations": [{"type": "symptom", "value": "咳嗽", "evidence": [{"field": "deidentified_text", "quote": "患者咳嗽。"}]}]}
        result = run_case_analysis(task)
        self.assertEqual(result["retrievalContext"]["cases"][0]["id"], self.documents[0].pk)
        self.assertEqual(model.call_args.args[1]["caseCorpus"]["version"], "test-v1")
        self.assertEqual(result["observations"][0]["evidence"][0]["quote"], "患者咳嗽。")

    def test_stomach_import_excludes_identity_and_account_columns(self):
        headers = ["编号", "主诉", "姓名", "姓名缩写", "病例号", "账户", "样本号"]
        payload = _make_document("胃病", CaseCorpusDocument.Category.STOMACH, 2, headers,
                                 ["demo", "胃痛", "PRIVATE-NAME", "PRIVATE-INITIALS", "PRIVATE-ID", "PRIVATE-ACCOUNT", "PRIVATE-SAMPLE"])
        self.assertNotIn("PRIVATE-", json.dumps(payload, ensure_ascii=False))

    def test_general_import_preserves_missing_complaint_original_and_source(self):
        headers = ["编号", "医家", "主诉", "主诉标注情况", "病历文本", "辨证", "治法", "处方", "姓名"]
        payload = make_general_document(headers, ["1", "合成医家", "", "原文无主诉标注", "合成原案咳嗽", "气虚", "益气", "合成方", "PRIVATE-NAME"], 2, "linglan.xlsx", "d" * 64)
        self.assertIsNone(payload["structured_data"]["主诉"])
        self.assertEqual(payload["structured_data"]["主诉标注情况"], "原文无主诉标注")
        self.assertEqual(payload["original_text"], "合成原案咳嗽")
        self.assertEqual(payload["source_record_id"], "linglan:1")
        self.assertNotIn("PRIVATE-NAME", json.dumps(payload, ensure_ascii=False))
        document = CaseCorpusDocument.objects.using("case_rag").create(release=self.release, **payload)
        detail = serialize_document(document, detail=True)
        self.assertEqual(detail["workbookName"], "linglan.xlsx")
        self.assertEqual(detail["sourceChecksumSha256"], "d" * 64)

    def run_general_import(self, rows, path, **options):
        headers = ["编号", "医家", "主诉", "主诉标注情况", "病历文本", "辨证", "治法", "处方"]
        sheet = SimpleNamespace(iter_rows=lambda **kwargs: iter([headers, *rows]))

        class Workbook:
            sheetnames = ["医家案例2000例"]
            def __getitem__(self, key):
                return sheet
            def close(self):
                pass

        output = io.StringIO()
        with patch("openpyxl.load_workbook", return_value=Workbook()):
            call_command("extend_case_rag", str(path), expected_source_count=2,
                         expected_total=self.release.record_count + 2, stdout=output, **options)
        return json.loads(output.getvalue())

    def test_merge_is_atomic_versioned_and_idempotent(self):
        rows = [[str(i), "合成医家", "咳嗽", "主诉：标注", f"合成原案 {i}", "气虚", "益气", "合成方"] for i in (1, 2)]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.xlsx"
            path.write_bytes(b"synthetic-import-fixture")
            preview = self.run_general_import(rows, path, dry_run=True)
            self.assertEqual(preview["addedCount"], 2)
            self.assertEqual(RagCorpusRelease.objects.using("case_rag").count(), 1)
            result = self.run_general_import(rows, path)
            current = active_release()
            self.assertEqual(current.pk, result["releaseId"])
            self.assertEqual(current.record_count, len(CaseCorpusDocument.Category.choices) + 2)
            self.release.refresh_from_db(using="case_rag")
            self.assertFalse(self.release.is_active)
            self.assertEqual(self.release.documents.count(), len(CaseCorpusDocument.Category.choices))
            copied = current.documents.get(source_record_id=self.documents[0].source_record_id)
            self.assertEqual(copied.content_sha256, self.documents[0].content_sha256)
            self.assertEqual(copied.source_workbook, "test.xlsx")
            self.assertEqual(copied.source_workbook_sha256, "a" * 64)
            again = self.run_general_import(rows, path)
            self.assertTrue(again["alreadyImported"])
            self.assertEqual(again["addedCount"], 0)
            self.assertEqual(again["releaseId"], current.pk)
            self.assertEqual(RagCorpusRelease.objects.using("case_rag").count(), 2)

    def test_duplicate_source_numbers_leave_active_corpus_unchanged(self):
        rows = [["1", "合成医家", "咳嗽", "主诉：标注", "合成原案", "气虚", "益气", "合成方"]] * 2
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.xlsx"
            path.write_bytes(b"synthetic-import-fixture")
            with self.assertRaises(CommandError):
                self.run_general_import(rows, path)
        self.assertEqual(active_release().pk, self.release.pk)
        self.assertEqual(RagCorpusRelease.objects.using("case_rag").count(), 1)

    @override_settings(CASE_MODEL_BASE_URL="http://127.0.0.1:8000/v1", CASE_MODEL_NAME="fixture", CASE_MODEL_VERSION="fixture-v1")
    @patch("apps.core.services.research_assistant.urllib.request.build_opener")
    def test_model_case_citations_are_checked_against_sent_records(self, opener):
        opener.return_value.open.return_value = io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps({"answer": "合成说明", "citations": ["case:1", "case:999"], "uncertainties": []})}}]}).encode())
        generated, _ = _validated_model_text("咳嗽", {"cases": [{"refId": "case:1", "originalExcerpt": "合成原案"}]})
        self.assertEqual(generated["citations"], ["case:1"])
