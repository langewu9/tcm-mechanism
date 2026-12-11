from django.test import SimpleTestCase

from apps.core.services.case_knowledge_graph import build_case_knowledge_graph
from apps.core.services.case_relation_mappings import mapping_knowledge, visit_relationship_mappings
from apps.core.services.case_visualization import _graph_records, case_mapping_fields


class VisitMappingTests(SimpleTestCase):
    def relationships(self, data):
        return visit_relationship_mappings(case_mapping_fields(data))

    def test_literature_candidates_do_not_turn_into_case_relations(self):
        result = self.relationships({
            "证型": "痰热壅肺证、肺肾两虚证",
            "治法治则": "清热化痰、温补肺肾",
            "西医病名": "肺纤维化",
        })
        self.assertEqual(result["confirmed"], [])
        self.assertEqual(len(result["review"]), 4)
        self.assertEqual(
            {(p["syndrome"], p["treatment"]): p["mappingIds"] for p in result["review"]},
            {("痰热壅肺证", "清热化痰"): ["ST-PF-04"], ("肺肾两虚证", "温补肺肾"): ["ST-PF-03"],
             ("痰热壅肺证", "温补肺肾"): [], ("肺肾两虚证", "清热化痰"): []},
        )

    def test_explicit_statement_applies_to_its_own_visit(self):
        data = {
            "证型": "气阴两虚证、痰湿阻肺证", "治法治则": "益气养阴、祛痰降逆",
            "按语点评": "辨证为气阴两虚，治以益气养阴。",
            "西医病名": "IPF", "诊次": "一诊", "病例组（去标识）": "示例组",
        }
        followup = {**data, "诊次": "二诊", "按语点评": "上诊辨证为气阴两虚，治以益气养阴。"}
        graph = build_case_knowledge_graph(_graph_records([
            ("ref:2", "医案", data), ("ref:3", "医案", followup),
        ], source="reference"), "医案")
        labels = {row["id"]: row["label"] for row in graph["nodes"]}
        relations = [row for row in graph["clinicalEdges"] if row["type"] == "treatment"]
        self.assertEqual([(row["visitId"], labels[row["source"]], labels[row["target"]]) for row in relations],
                         [("visit:00001", "气阴两虚证", "益气养阴")])
        self.assertTrue(relations[0]["explicit"])
        self.assertEqual(relations[0]["evidence"][-1]["value"], "辨证为气阴两虚，治以益气养阴")
        self.assertEqual(sum(row["type"] == "records_treatment" for row in graph["edges"]), 4)

    def test_conditional_combined_and_previous_visit_statements_stay_pending(self):
        for note in (
            "若辨证为气阴两虚，治以益气养阴。",
            "辨证为气阴两虚、痰湿阻肺，治以益气养阴。",
            "辨证为气阴两虚，拟治以益气养阴。",
            "指南：辨证为气阴两虚，治以益气养阴。",
        ):
            with self.subTest(note=note):
                result = self.relationships({
                    "证型": "气阴两虚证、痰湿阻肺证", "治法治则": "益气养阴", "按语点评": note,
                })
                self.assertFalse(result["confirmed"])
                self.assertEqual(len(result["review"]), 2)

    def test_draft_candidate_requires_matching_scope_and_remains_pending(self):
        data = {"证型": "肺气虚证", "治法治则": "补肺益气"}
        ipf = self.relationships({**data, "西医病名": "特发性肺纤维化"})
        ild = self.relationships({**data, "西医病名": "间质性肺疾病"})
        self.assertEqual(ipf["review"][0]["mappingIds"], ["ST-IPF-02"])
        self.assertEqual(ild["review"][0]["mappingIds"], [])
        self.assertFalse(ipf["confirmed"])

    def test_documented_diseases_keep_original_entities_and_source(self):
        data = {
            "中医病名": "肺痹", "西医病名": "间质性肺疾病",
            "西医诊断依据": "外院胸部检查提示肺纤维化。",
        }
        graph = build_case_knowledge_graph(_graph_records([
            ("ref:2", "医案", data), ("ref:3", "医案", {"中医病名": "肺痹"}),
        ], source="reference"), "医案")
        nodes = {node["id"]: node for node in graph["nodes"]}
        relation, = (row for row in graph["clinicalEdges"] if row["type"] == "disease_correspondence")
        self.assertEqual(nodes[relation["source"]]["type"], "tcm_diagnosis")
        self.assertEqual(nodes[relation["target"]]["type"], "western_diagnosis")
        self.assertFalse(relation["explicit"])
        self.assertEqual(relation["properties"]["relationBasis"], "literature_scope")
        self.assertEqual(relation["evidence"][-1]["literature"]["page"], "89")
        self.assertEqual(nodes[relation["visitId"]]["researchDisease"]["code"], "ild_fibrosis_review")
        self.assertFalse(nodes[relation["visitId"]]["researchDisease"]["included"])

    def test_uncertain_disease_fields_do_not_create_correspondence(self):
        for data in (
            {"中医病名": "肺痹，待排", "西医病名": "间质性肺疾病"},
            {"中医病名": "肺痹", "西医病名": "间质性肺疾病，待排"},
        ):
            self.assertEqual(self.relationships(data)["diseasePairs"], [])

    def test_fibrosis_cohort_uses_definite_western_diagnoses(self):
        expectations = {
            "特发性肺间质纤维化": ("ipf", True),
            "肺间质纤维化": ("pf", True),
            "干燥综合征继发肺间质纤维化": ("secondary", True),
            "纤维化性间质性肺疾病": ("fibrotic_ild", True),
            "不排除肺纤维化": ("review", False),
            "肺纤维化，待排": ("review", False),
            "间质性肺疾病": ("ild_only", False),
            "间质性肺疾病；考虑UIP": ("ild_fibrosis_review", False),
            "PPF": ("ppf_review", False),
            "IPF、继发性肺纤维化": ("review", False),
        }
        for diagnosis, expected in expectations.items():
            with self.subTest(diagnosis=diagnosis):
                result = self.relationships({"西医病名": diagnosis})
                self.assertEqual((result["researchDisease"]["code"], result["researchDisease"]["included"]), expected)
        self.assertIsNone(self.relationships({"中医病名": "肺痿"})["researchDisease"])

    def test_case_review_requires_the_document_visit_and_matching_anchors(self):
        reviewed = mapping_knowledge()["reviewed_visits"][0]
        data = {
            "证型": "风邪犯肺、肝郁血瘀证", "治法治则": "益气开郁、疏风宣肺、活血通络、兼止咳化痰",
            "诊次": "一诊",
            "按语点评": "辨证为风邪犯肺、肝郁血瘀，部分药物等疏风宣肺，部分药物等疏肝解郁兼活血。",
        }
        record = case_mapping_fields(data, reviewed["sourceRecordId"])
        result = visit_relationship_mappings(record)
        self.assertEqual([(p["syndrome"], p["treatment"]) for p in result["confirmed"]],
                         [("风邪犯肺", "疏风宣肺")])
        self.assertEqual(len(result["review"]), 7)
        self.assertEqual([p["treatment"] for p in result["review"] if p["status"] == "priority_review"], ["活血通络"])
        for overrides in ({"ordinal": 2}, {"source_record_id": "ref:unrelated"}, {"mapping_evidence": {}}):
            self.assertFalse(visit_relationship_mappings({**record, **overrides})["confirmed"])
