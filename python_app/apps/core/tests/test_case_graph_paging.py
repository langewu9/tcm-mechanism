from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.core.models import AnalysisTask


class CaseGraphPagingTests(APITestCase):
    def setUp(self):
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
