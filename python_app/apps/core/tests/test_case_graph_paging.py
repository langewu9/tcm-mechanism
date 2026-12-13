import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework.throttling import ScopedRateThrottle

from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.core.models import AnalysisTask, MedicalCase, SensitiveAccessEvent
from apps.core.services.case_knowledge_graph import build_case_knowledge_graph
from apps.core.services.case_visualization import _graph_records
from apps.core.throttling import CaseVisualizationSubmissionThrottle, ResearchSubmissionThrottle


class CaseGraphPrescriptionTests(SimpleTestCase):
    def test_doses_belong_to_actual_prescriptions_by_visit(self):
        visits = [
            {"case_group": "sample", "source_row": row, "ordinal": row - 1,
             "herbs": ["黄芪"], "prescription_text": f"黄芪{dose}g"}
            for row, dose in ((2, 30), (3, 45))
        ]
        graph = build_case_knowledge_graph(visits, "测试工作表")
        herb, = [node for node in graph["nodes"] if node["type"] == "herb"]
        self.assertNotIn("dose", herb["properties"])
        recorded = [edge for edge in graph["clinicalEdges"] if edge["type"] == "composition"]
        self.assertEqual([(edge["visitId"], edge["target"], edge["properties"]["dose"]) for edge in recorded],
                         [("visit:00001", herb["id"], "30g"), ("visit:00002", herb["id"], "45g")])

    def test_shared_and_repeated_doses_are_kept(self):
        record = {"case_group": "sample", "source_row": 2, "ordinal": 1,
                  "herbs": ["茯苓", "泽泻", "黄芪"],
                  "prescription_text": "茯苓，泽泻各10g；黄芪30g，黄芪45g"}
        graph = build_case_knowledge_graph([record], "测试工作表")
        names = {node["id"]: node["label"] for node in graph["nodes"]}
        actual = {names[edge["target"]]: edge["properties"]["dose"]
                  for edge in graph["clinicalEdges"] if edge["type"] == "composition"}
        self.assertEqual(actual, {"茯苓": "10g", "泽泻": "10g", "黄芪": "30g / 45g"})


    def test_addition_basis_is_linked_to_its_prescription(self):
        med = {
            "诊次": "一诊",
            "病例组（去标识）": "local-test",
            "处方": "补肺汤加紫菀",
            "方药（含剂量）": "紫菀10g，黄芪30g",
            "症状标签": "咳嗽、气短",
            "按语点评": "因咳嗽，加用紫菀。若气短可加黄芪。",
        }
        repeat = {**med, "诊次": "二诊", "按语点评": "因气短，加用紫菀。"}
        records = _graph_records([("ref:2", "医案", med), ("ref:3", "医案", repeat)], source="reference")
        graph = build_case_knowledge_graph(records, "医案", formula_members={
            "补肺汤": {"人参": [{"field": "方剂目录", "sourceRecordId": "formula-entry-1"}]}
        })
        types = {node["id"]: node for node in graph["nodes"]}
        rows = graph["clinicalEdges"]
        basis = [edge for edge in rows if edge["type"] == "addition_basis"]
        self.assertEqual([(types[e["source"]]["label"], types[e["target"]]["label"]) for e in basis],
                         [("咳嗽", "紫菀"), ("气短", "紫菀")])
        for row in basis:
            addition = next(edge for edge in rows if edge["id"] == row["properties"]["additionEdgeId"])
            self.assertEqual(addition["source"], row["properties"]["prescriptionId"])
            self.assertEqual(addition["visitId"], row["visitId"])
            self.assertEqual(addition["target"], row["target"])
            self.assertNotIn("dose", addition["properties"])
            self.assertIn("加用紫菀", row["evidence"][0]["value"])
        for relation, expected_target in (("base", "补肺汤"), ("formula_composition", "人参")):
            self.assertEqual({types[e["target"]]["label"] for e in rows if e["type"] == relation}, {expected_target})
        actual = [e for e in rows if e["type"] == "composition" and types[e["target"]]["label"] == "紫菀"]
        self.assertEqual([e["properties"]["dose"] for e in actual], ["10g", "10g"])
        self.assertNotIn("人参", {types[e["target"]]["label"] for e in rows if e["type"] == "composition"})


    def test_addition_reason_can_be_an_explicit_observation_in_the_comment(self):
        data = {
            "诊次": "一诊", "主诉": "活动后胸闷", "处方": "补肺汤加减",
            "方药（含剂量）": "薤白10g，丹参15g",
            "按语点评": "胸闷，加薤白通阳行气。因血瘀，加用丹参。",
        }
        graph = build_case_knowledge_graph(_graph_records([("ref:2", "医案", data)], source="reference"), "医案")
        names = {node["id"]: node["label"] for node in graph["nodes"]}
        basis = [e for e in graph["clinicalEdges"] if e["type"] == "addition_basis"]
        self.assertEqual([(names[e["source"]], names[e["target"]]) for e in basis], [("胸闷", "薤白")])
        self.assertEqual(basis[0]["evidence"][0]["value"], "胸闷，加薤白")

    def test_documented_imaging_target_matches_the_same_visits_observation(self):
        data = {
            "诊次": "一诊", "辅助检查": "磨玻璃渗出影",
            "方药（含剂量）": "薏苡仁15g",
            "按语点评": "针对磨玻璃影加薏苡仁利湿化饮。",
        }
        graph = build_case_knowledge_graph(_graph_records([("ref:2", "医案", data)], source="reference"), "医案")
        names = {node["id"]: node["label"] for node in graph["nodes"]}
        basis = [e for e in graph["clinicalEdges"] if e["type"] == "addition_basis"]
        self.assertEqual([(names[e["source"]], names[e["target"]]) for e in basis], [("磨玻璃影", "薏苡仁")])
        self.assertEqual(basis[0]["evidence"][0]["value"], "针对磨玻璃影加薏苡仁")

    def test_reference_case_identity_is_shared_but_visit_origins_are_distinct(self):
        group = "PF-0123456789abcdef"
        data = {"诊次": "一诊", "病例组（去标识）": group}
        input_rows = [
            ("ref:0002", "实体模板", data, 101, "样例.xlsx"),
            ("ref:0008", "实体模板", {**data, "诊次": "二诊"}, 102, "样例.xlsx"),
        ]
        graph = build_case_knowledge_graph(_graph_records(input_rows, source="reference"), "实体模板")
        case, = [node for node in graph["nodes"] if node["type"] == "case"]
        self.assertEqual(case["label"], group)
        props = [node["properties"] for node in graph["nodes"] if node["type"] == "visit"]
        self.assertEqual([(r["病例主标识"], r["诊次序号"], r["来源文件"], r["来源表"], r["来源行"], r["参考医案ID"])
                          for r in props],
                         [(group, 1, "样例.xlsx", "实体模板", 2, 101), (group, 2, "样例.xlsx", "实体模板", 8, 102)])


class CaseGraphPagingTests(APITestCase):
    databases = {"default", "case_rag"}

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.owner = get_user_model().objects.create_user(username="case-graph-page-owner")
        self.other = get_user_model().objects.create_user(username="case-graph-page-other")
        self.graph = {
            "view": "relations",
            "caseCount": 1,
            "includedVisitCount": 1,
            "entityCount": 4,
            "relationshipCount": 2,
            "nodes": [
                {"id": "case:0001", "type": "case", "label": "病例 0001", "properties": {}, "evidence": []},
                {"id": "visit:00001", "type": "visit", "label": "第 1 诊", "properties": {}, "evidence": []},
                {"id": "syndrome:test", "type": "syndrome", "label": "测试证型", "properties": {}, "evidence": []},
                {"id": "symptom:test", "type": "symptom", "label": "测试症状", "properties": {}, "evidence": []},
            ],
            "edges": [
                {"id": "edge:1", "source": "case:0001", "target": "visit:00001", "type": "has_visit", "evidence": []},
            ],
            "clinicalEdges": [
                {"id": "clinical:1", "source": "syndrome:test", "target": "symptom:test",
                 "type": "syndrome_manifestation", "label": "临床表虚", "visitId": "visit:00001",
                 "explicit": True, "evidence": [{"sheet": "医案", "row": 1}]},
                {"id": "clinical:2", "source": "symptom:test", "target": "syndrome:test",
                 "type": "basis", "label": "辨证依据", "visitId": "visit:00001",
                 "explicit": True, "evidence": [{"sheet": "医案", "row": 1}]},
            ],
        }
        self.task = AnalysisTask.objects.create(
            owner=self.owner,
            created_by=self.owner,
            task_type=AnalysisTask.TaskType.CASE_VISUALIZATION,
            status=AnalysisTask.Status.SUCCEEDED,
            input_parameters={"analysisKind": "case_visualization", "name": "医案知识图谱"},
            result=self.graph,
        )
        self.client.force_authenticate(self.owner)

    def page(self, **params):
        return self.client.get(reverse("case-visualization-graph", args=[self.task.pk]), params)

    def test_index_is_paginated_and_scoped_edges_keep_direction_and_evidence(self):
        index = self.page(collection="nodes", limit=2)
        self.assertEqual(index.status_code, 200)
        self.assertEqual([node["id"] for node in index.data["results"]], ["case:0001", "visit:00001"])
        self.assertTrue(index.data["hasMore"])

        visit = self.page(collection="clinicalEdges", mode="visit", key="visit:00001", evidence="true")
        self.assertEqual(visit.status_code, 200)
        self.assertEqual([edge["type"] for edge in visit.data["results"]], ["syndrome_manifestation", "basis"])
        self.assertEqual(visit.data["results"][0]["source"], "syndrome:test")
        self.assertEqual(visit.data["results"][0]["target"], "symptom:test")
        evidence_page = self.page(collection="clinicalEdges", mode="visit", key="visit:00001", evidence="true")
        self.assertEqual(evidence_page.data["results"][0]["evidence"][0]["row"], 1)

        entity = self.page(collection="clinicalEdges", mode="entity", key="symptom:test", evidence="true")
        self.assertEqual({edge["type"] for edge in entity.data["results"]}, {"syndrome_manifestation", "basis"})

    def test_graph_detail_is_deferred_and_other_users_cannot_read_pages(self):
        detail = self.client.get(reverse("analysis-task-detail", args=[self.task.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.data["result"]["graphDataDeferred"])
        self.assertNotIn("nodes", detail.data["result"])
        self.assertNotIn("clinicalEdges", detail.data["result"])

        self.client.force_authenticate(self.other)
        self.assertEqual(self.page(collection="nodes").status_code, 404)

    def test_entity_index_skips_structure_nodes_and_visits_name_their_case(self):
        entities = self.page(collection="nodes", entities_only="true")
        self.assertEqual(entities.status_code, 200)
        self.assertEqual([node["type"] for node in entities.data["results"]], ["syndrome", "symptom"])

        visits = self.page(collection="nodes", entity_type="visit")
        self.assertEqual(visits.data["results"][0]["properties"]["病例"], "病例 0001")

    def test_saved_graph_recovers_the_exact_reference_row(self):
        group = "PF-0123456789abcdef"
        release = RagCorpusRelease.objects.using("case_rag").create(
            name="测试医案库", version="saved-case-test", workbook_name="复核样例.xlsx",
            checksum_sha256="a" * 64, record_count=1,
        )
        doc = CaseCorpusDocument.objects.using("case_rag").create(
            release=release, source_record_id="test:0008", source_sheet="医案",
            category="fibrosis_test", title="测试医案", content_sha256="b" * 64,
            structured_data={"诊次": "一诊", "病例组（去标识）": group},
        )
        self.graph["source"] = {"key": "reference", "version": release.version,
                                "checksumSha256": release.checksum_sha256, "category": "fibrosis_test"}
        visit = self.graph["nodes"][1]
        visit["properties"]["来源行"] = 8
        visit["evidence"] = [{"sheet": "医案", "row": 8, "field": "诊次"}]
        self.task.result = self.graph
        self.task.save(update_fields=["result"])
        page = self.page(collection="nodes", entity_type="visit")
        props = page.data["results"][0]["properties"]
        self.assertEqual((props["病例主标识"], props["来源文件"], props["来源行"], props["参考医案ID"]),
                         (group, "复核样例.xlsx", 8, doc.pk))

        visit["evidence"][0]["row"] = 9
        self.task.save(update_fields=["result"])
        page = self.page(collection="nodes", entity_type="visit")
        self.assertNotIn("来源记录编号", page.data["results"][0]["properties"])

        # A legacy row whose evidence no longer matches must not open a guessed document.
        self.assertEqual(self.graph_reference().status_code, 404)

    def graph_reference(self, visit_id="visit:00001"):
        return self.client.get(reverse("case-visualization-graph-reference", args=[self.task.pk, visit_id]))

    def save_reference_graph(self, *, legacy=False):
        for active, version, text in [(False, "saved", "存档原文"), (True, "current", "同号新版原文")]:
            release = RagCorpusRelease.objects.using("case_rag").create(
                name="示例库", version=version, checksum_sha256=("a" if active else "b") * 64,
                workbook_name="示例.xlsx", record_count=1, is_active=active,
            )
            doc = CaseCorpusDocument.objects.using("case_rag").create(
                release=release, source_record_id="test:0008", source_sheet="医案", category="fibrosis_test",
                title="合成医案", original_text=text, content_sha256="c" * 64, structured_data={},
            )
            if not active:
                saved = doc

        self.graph["source"] = {"key": "reference", "version": saved.release.version,
                                "checksumSha256": saved.release.checksum_sha256, "category": "fibrosis_test"}
        visit = self.graph["nodes"][1]
        visit["evidence"] = [{"sheet": "医案", "row": 8, "field": "诊次"}]
        if not legacy:
            visit["properties"] = {"来源记录编号": saved.source_record_id, "来源表": saved.source_sheet,
                                   "参考医案ID": saved.pk}
        self.task.result = self.graph
        self.task.save(update_fields=["result"])
        return saved

    def test_reference_opens_stored_version_even_if_active_record_has_same_number(self):
        saved = self.save_reference_graph()
        response = self.graph_reference()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], saved.pk)
        self.assertEqual(response.data["sourceVersion"], "saved")
        self.assertEqual(response.data["originalText"], "存档原文")
        self.assertFalse(response.data["isActiveRelease"])
        event = SensitiveAccessEvent.objects.get(request_id=response["X-Request-ID"])
        self.assertEqual(event.operation, "case_visualization.graph_reference")
        self.assertEqual(event.resources, [{"type": "task", "id": self.task.pk, "ownerId": self.owner.pk}])

    def test_current_reference_still_opens_by_exact_id(self):
        self.save_reference_graph()
        current = CaseCorpusDocument.objects.using("case_rag").select_related("release").get(release__is_active=True)
        self.graph["source"].update(version=current.release.version, checksumSha256=current.release.checksum_sha256)
        self.graph["nodes"][1]["properties"]["参考医案ID"] = current.pk
        self.task.save(update_fields=["result"])
        response = self.graph_reference()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["originalText"], "同号新版原文")
        self.assertTrue(response.data["isActiveRelease"])

    def test_legacy_reference_uses_verified_sheet_and_row_even_if_number_was_removed(self):
        saved = self.save_reference_graph(legacy=True)
        CaseCorpusDocument.objects.using("case_rag").filter(release__is_active=True).update(source_record_id="new:0009")
        self.assertEqual(self.graph_reference().data["id"], saved.pk)
        self.task.refresh_from_db()
        self.assertEqual(self.task.result["nodes"][1]["properties"], {})

    def test_reference_never_falls_back_when_provenance_does_not_match(self):
        self.save_reference_graph()
        for target, key, value in [
            (self.graph["source"], "version", "missing"),
            (self.graph["source"], "checksumSha256", "f" * 64),
            (self.graph["source"], "key", "mine"),
            (self.graph["nodes"][1]["properties"], "来源记录编号", "0008"),
            (self.graph["nodes"][1]["properties"], "参考医案ID", -1),
        ]:
            with self.subTest(field=key):
                original = target[key]
                target[key] = value
                self.task.save(update_fields=["result"])
                self.assertEqual(self.graph_reference().status_code, 404)
                target[key] = original
        self.assertFalse(SensitiveAccessEvent.objects.exists())

    def test_reference_requires_owned_graph_and_matching_visit(self):
        self.save_reference_graph()
        self.assertEqual(self.graph_reference("case:0001").status_code, 404)
        self.assertEqual(self.graph_reference("visit:00002").status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.graph_reference().status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.graph_reference().status_code, 401)
        self.assertFalse(SensitiveAccessEvent.objects.exists())

    @patch("config.access_audit.SensitiveAccessEvent.objects.create", side_effect=DatabaseError("synthetic error"))
    def test_reference_is_withheld_on_audit_failure(self, _failure):
        self.save_reference_graph()
        response = self.graph_reference()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "ACCESS_AUDIT_UNAVAILABLE")

    def test_all_graph_page_branches_and_the_export_are_audited(self):
        responses = [
            (self.page(collection="nodes"), "case_visualization.graph_page", "view"),
            (self.page(collection="nodes", mode="visit", key="visit:00001"),
             "case_visualization.graph_page", "view"),
            (self.page(collection="clinicalEdges", mode="visit", key="visit:00001", evidence=True),
             "case_visualization.graph_page", "view"),
            (self.client.get(reverse("case-visualization-export", args=[self.task.pk])),
             "case_visualization.export", "download"),
        ]
        for response, operation, action in responses:
            with self.subTest(operation=operation, request_id=response["X-Request-ID"]):
                self.assertEqual(response.status_code, 200)
                event = SensitiveAccessEvent.objects.get(request_id=response["X-Request-ID"])
                self.assertEqual((event.actor, event.operation, event.action), (self.owner, operation, action))
                self.assertEqual(event.resources, [
                    {"type": "task", "id": self.task.pk, "ownerId": self.owner.pk},
                ])
                response.close()

    def test_rejected_graph_reads_do_not_record_an_access(self):
        export_url = reverse("case-visualization-export", args=[self.task.pk])
        self.assertEqual(self.page(collection="unknown").status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.page(collection="nodes").status_code, 404)
        self.assertEqual(self.client.get(export_url).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.page(collection="nodes").status_code, 401)
        self.assertEqual(self.client.get(export_url).status_code, 401)
        self.assertFalse(SensitiveAccessEvent.objects.exists())

    def test_graph_creation_records_the_task_and_the_authorized_personal_source(self):
        case = MedicalCase.objects.create(
            owner=self.owner, title="合成医案", deidentified_text="合成病历正文",
            structured_data={"症状标签": ["合成症状"]},
        )
        MedicalCase.objects.create(owner=self.other, title="另一账号的医案")
        MedicalCase.objects.create(owner=self.owner, title="已归档医案", archived_at=timezone.now())
        response = self.client.post(
            reverse("case-visualizations"), {"source": "mine", "analysis": "relations"}, format="json",
        )
        self.assertEqual(response.status_code, 201)
        task = AnalysisTask.objects.get(pk=response.data["id"], owner=self.owner)
        self.assertTrue(response.data["result"]["graphDataDeferred"])
        event = SensitiveAccessEvent.objects.get(request_id=response["X-Request-ID"])
        self.assertEqual((event.actor, event.operation, event.action, event.method, event.status_code),
                         (self.owner, "case_visualization.create", "analyze", "POST", 201))
        self.assertEqual(event.resources, [
            {"type": "task", "id": task.pk, "ownerId": self.owner.pk},
            {"type": "case", "id": case.pk, "ownerId": self.owner.pk},
        ])

    @patch("config.access_audit.SensitiveAccessEvent.objects.create", side_effect=DatabaseError("synthetic error"))
    def test_audit_failure_withholds_graph_data_and_rolls_back_creation(self, record_failure):
        MedicalCase.objects.create(
            owner=self.owner, title="合成医案", structured_data={"症状标签": ["合成症状"]},
        )
        responses = [
            self.page(collection="nodes"),
            self.client.get(reverse("case-visualization-export", args=[self.task.pk])),
            self.client.post(
                reverse("case-visualizations"), {"source": "mine", "analysis": "relations"}, format="json",
            ),
        ]
        for response in responses:
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "ACCESS_AUDIT_UNAVAILABLE")
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(record_failure.call_count, 3)
        self.assertEqual(AnalysisTask.objects.count(), 1)
        self.assertFalse(SensitiveAccessEvent.objects.exists())

    def test_graph_page_and_export_have_separate_per_account_limits(self):
        export_url = reverse("case-visualization-export", args=[self.task.pk])
        with patch.dict(ScopedRateThrottle.THROTTLE_RATES, {"case_graph_page": "1/min", "case_graph_export": "1/min"}):
            self.assertEqual(self.page(collection="nodes").status_code, 200)
            rejected_page = self.page(collection="nodes")
            self.assertEqual(rejected_page.status_code, 429)
            self.assertEqual(rejected_page.json()["error"]["code"], "RATE_LIMITED")
            self.assertIn("Retry-After", rejected_page)
            export = self.client.get(export_url)
            self.assertEqual(export.status_code, 200)
            export.close()
            rejected_export = self.client.get(export_url)
            self.assertEqual(rejected_export.status_code, 429)
            self.assertIn("Retry-After", rejected_export)
            other_task = AnalysisTask.objects.create(
                owner=self.other, task_type=AnalysisTask.TaskType.CASE_VISUALIZATION,
                status=AnalysisTask.Status.SUCCEEDED, result=self.graph,
            )
            self.client.force_authenticate(self.other)
            other_page = self.client.get(reverse("case-visualization-graph", args=[other_task.pk]), {"collection": "nodes"})
            self.assertEqual(other_page.status_code, 200)
        self.assertEqual(SensitiveAccessEvent.objects.count(), 3)

    def test_graph_creation_uses_both_research_submission_budgets(self):
        MedicalCase.objects.create(
            owner=self.owner, title="合成医案", structured_data={"症状标签": ["合成症状"]},
        )
        url = reverse("case-visualizations")
        params = {"source": "mine", "analysis": "relations"}
        for throttle in (ResearchSubmissionThrottle, CaseVisualizationSubmissionThrottle):
            with self.subTest(throttle=throttle.scope), patch.object(throttle, "get_rate", return_value="1/min"):
                cache.clear()
                self.assertEqual(self.client.post(url, params, format="json").status_code, 201)
                rejected = self.client.post(url, params, format="json")
                self.assertEqual(rejected.status_code, 429)
                self.assertIn("Retry-After", rejected)
                self.assertEqual(self.client.get(url, {"source": "mine"}).status_code, 200)
        self.assertEqual(AnalysisTask.objects.count(), 3)

    def test_graph_export_streams_the_complete_unicode_json_in_chunks(self):
        evidence = [{"value": "合成病例证据" * 50, "row": index} for index in range(500)]
        self.graph["nodes"][0]["evidence"] = evidence
        self.task.result = self.graph
        self.task.save(update_fields=["result"])
        response = self.client.get(reverse("case-visualization-export", args=[self.task.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.streaming)
        self.assertNotIn("Content-Length", response)
        self.assertIn("attachment", response["Content-Disposition"])
        chunks = list(response.streaming_content)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(json.loads(b"".join(chunks)), self.graph)
