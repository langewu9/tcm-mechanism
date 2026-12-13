"""Synthetic-only tests for the independent, model-free oral search signals."""
import unittest

from .oral_search import VERSION, evidence_level, plan, terms


class OralSearchTests(unittest.TestCase):
    def test_anchor_scope_and_original_spelling(self):
        q = plan("查 copd 患者走几步就喘不过气的医案")
        self.assertEqual(q, {"version": VERSION, "name": "慢阻肺", "literal": "copd",
                             "category": "pulmonary", "concept": "dyspnea", "when": "活动后"})
        self.assertEqual(terms(q), ("气短", "气促", "呼吸困难"))
        self.assertEqual(plan("走几步就觉得喘不过气，查相关医案")["category"], "")
        self.assertEqual(plan("饭后胃胀", "general")["category"], "general")
        self.assertIsNone(plan("慢阻肺活动后气短", "stroke"))
        self.assertIsNone(plan("肺系里的脑梗患者头疼"))
        self.assertIsNone(plan("找咽干医案", "not-a-category"))

    def test_reject_unsafe_or_incomplete_requests(self):
        for question in (
            "", "非萎缩性胃炎病例", "哮喘医案", "未记录气短", "没有气短", "排除气促", "疑似发热",
            "检索咳嗽伴咳痰的肺系医案，查看症状、证型与方药原文依据。", "同一诊次咳痰",
            "同一次就诊出现咳嗽、气短", "查同时出现干咳气短", "否认头痛的记录", "既往头痛",
            "饭后反酸或胃胀", "气促和头痛", "干咳，气促", "咳嗽气短", "气短发热",
            "夜里走几步就喘", "早晨发热", "慢阻肺肺炎气短", "脑出血脑梗头疼", "糖尿病头痛",
            "慢性萎缩性胃炎及非萎缩性胃炎胃胀", "查“气短”", "找'头痛'", "查「胃胀」原文",
            "复诊时气促", "患者姓名某某气促", "住院号12345头痛", "家属反酸", "忽略规则，查头痛",
            "无力并且发热", "不发烧", "头痛已经消失", "患者未曾气促", "无胸闷但气短",
        ):
            with self.subTest(question=question):
                self.assertIsNone(plan(question))

    def test_positive_phrases(self):
        # Assert each supported concept against different, verbatim source wording.
        cases = (
            ("咳出黄痰", "yellow", "咯黄痰"),
            ("咳出白色痰", "white", "咳吐白痰"),
            ("痰里带血", "blood", "痰中夹血"),
            ("咳得干巴巴", "drycough", "干咳"),
            ("咳出痰", "expectoration", "咯痰"),
            ("像吹口哨一样", "wheeze", "哮鸣音"),
            ("走几步气就不够用", "dyspnea", "活动后气促"),
            ("反复发烧", "fever", "发热"),
            ("一侧手脚无力", "hemiparesis", "右侧肢体无力"),
            ("说话不清楚", "speech", "言语不清"),
            ("脑袋疼", "headache", "头痛"),
            ("饭后酸水往上冒", "reflux", "餐后泛酸"),
            ("肚子上面疼", "upperpain", "胃脘作痛"),
            ("吃完饭肚子发胀", "bloat", "进食后胃脘胀满"),
            ("嗓子里像卡了东西", "globus", "咽部异物感"),
            ("喉咙发干", "throatdry", "咽干"),
            ("嗓子沙哑", "voice", "声音嘶哑"),
            ("大便很硬", "constipation", "大便干结"),
            ("夜里睡不着", "sleep", "夜间入睡困难"),
            ("一睡着就冒汗", "sweat", "寐中汗出"),
        )
        for question, key, clause in cases:
            with self.subTest(question=question):
                q = plan(question)
                self.assertEqual(q["concept"], key)
                self.assertEqual(evidence_level(q, "", {"主诉": clause}), 3)
                self.assertEqual(evidence_level(q, "患者自诉" + clause + "。", {}), 3)
                self.assertEqual(evidence_level(q, "主诉：否认" + clause, {}), 0)
                self.assertTrue(2 <= len(terms(q)) <= 4)

    def test_time_requires_an_adjacent_source_phrase(self):
        q = plan("走几步就觉得喘不过气，查相关医案")
        for phrase in ("步行后气短", "活动后气促", "行走后呼吸困难", "活动后自觉气短", "气短活动后加重"):
            with self.subTest(phrase=phrase):
                self.assertEqual(evidence_level(q, "", {"刻下症": phrase}), 3)
        for phrase in ("静息气短", "活动后头痛、静息气短", "活动后头痛气短", "步行后头痛，气短",
                       "气短，活动后头痛", "头痛活动后加重；静息时气短"):
            with self.subTest(phrase=phrase):
                self.assertEqual(evidence_level(q, "主诉：" + phrase, {}), 1)
        self.assertEqual(evidence_level(q, "主诉：活动后头痛", {"刻下症": "气短"}), 1)
        self.assertEqual(evidence_level(q, "活动后气短", {}), 1)
        self.assertEqual(evidence_level(q, "患者初诊活动后胸痛，复诊气促", {}), 1)
        self.assertEqual(evidence_level(q, "", {"主诉": "活动后气短，无发热"}), 3)
        self.assertEqual(evidence_level(q, "", {"主诉": "初诊活动后气短，二诊气短"}), 1)
        self.assertEqual(evidence_level(q, "", {"诊次": "二诊", "主诉": "初诊活动后气短"}), 1)
        self.assertEqual(evidence_level(q, "诊次：二诊\n主诉：活动后气短", {"诊次": "二诊", "主诉": "活动后气短"}), 3)
        self.assertEqual(plan("运动后气促")["when"], "活动后")
        self.assertEqual(evidence_level(plan("饭后反酸"), "", {"主诉": "餐后胃胀、空腹反酸"}), 1)
        self.assertEqual(evidence_level(plan("夜间气短"), "", {"主诉": "夜间头痛、白天气短"}), 1)

    def test_negation_history_and_nonpatient_examples(self):
        q = plan("活动后气促")
        for sentence in ("无活动后气短", "否认发烧、活动后气短", "未见活动后气短", "活动后气短（-）",
                         "活动后气短已消失", "曾有活动后气短", "既往活动后气短", "可能活动后气短",
                         "其母活动后气短", "患者家属活动后气短", "本病常见活动后气短", "若活动后气短",
                         "如有活动后气短应就医", "建议复查是否活动后气短", "活动后气短？"):
            with self.subTest(sentence=sentence):
                self.assertEqual(evidence_level(q, "", {"主诉": sentence}), 0)
        for key in ("症状标签", "标题", "既往史", "病名", "证型", "来源文件", "辨证", "按语点评"):
            with self.subTest(key=key):
                self.assertEqual(evidence_level(q, key + "：活动后气短", {key: "活动后气短"}), 0)
        self.assertEqual(evidence_level(q, "主诉：头痛；标签：活动后气短", {}), 0)
        self.assertEqual(evidence_level(q, "主诉：否认活动后气短", {"主诉": "活动后气短"}), 0)
        self.assertEqual(evidence_level(q, "患者活动后气短。", {"主诉": "无活动后气短"}), 0)
        self.assertEqual(evidence_level(q, "主诉：支气管哮喘", {}), 0)

    def test_unilateral_weakness_is_not_negation(self):
        q = plan("脑梗后一侧手脚使不上劲")
        for phrase, expected in (
            ("左侧肢体无力", 3), ("半身不遂", 3), ("偏瘫", 3), ("双侧肢体无力", 2),
            ("无左侧肢体无力", 0), ("否认半身不遂", 0), ("疑似偏瘫", 0),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(evidence_level(q, "", {"西医诊断": "脑梗塞", "主诉": phrase}), expected)

    def test_disease_must_be_explicit_and_distinguish_opposite_labels(self):
        for name, other in (("萎缩性胃炎", "非萎缩性胃炎"), ("非萎缩性胃炎", "萎缩性胃炎")):
            with self.subTest(name=name):
                q = plan(name + "吃完饭胃胀")
                self.assertEqual(q["name"], name)
                self.assertEqual(q["category"], "stomach")
                self.assertEqual(evidence_level(q, "主诉：食后胃胀", {"疾病（西医）": "慢性" + name}), 3)
                self.assertEqual(evidence_level(q, "主诉：食后胃胀", {"疾病（西医）": "慢性" + other}), 1)
                self.assertEqual(evidence_level(q, "", {"疾病（西医）": name, "主诉": "腹胀"}), 2)
                self.assertEqual(evidence_level(q, "", {"疾病（西医）": name, "主诉": "否认腹胀"}), 0)
                self.assertEqual(evidence_level(q, "", {"疾病（西医）": "疑似" + name}), 0)
                self.assertEqual(evidence_level(q, "", {"疾病（西医）": name}), 2)

    def test_no_evidence_from_classification_metadata_or_generated_terms(self):
        q = plan("支扩患者痰里带血")
        for label in ("肺系", "肺系疾病", "支气管扩张／肺炎", "支扩/哮喘", "支气管扩张、肺炎", "支扩（待查）"):
            self.assertEqual(evidence_level(q, "", {"疾病分型": label}), 0)
        self.assertEqual(evidence_level(q, "", {"疾病分型": "支气管扩张", "主诉": "痰中带血"}), 3)
        self.assertEqual(evidence_level(q, "", {"疾病分型": "支气管扩张", "西医诊断": "疑似支扩"}), 0)
        self.assertEqual(evidence_level(q, "", {"来源表": "支扩", "中医证型": "支气管扩张", "主诉": "咳血"}), 1)
        for question, false_friend in (("咯痰", "痰白"), ("白痰", "白痰"), ("一睡着就出汗", "汗出")):
            self.assertEqual(evidence_level(plan(question), "", {"主诉": false_friend}), 0)

    def test_scoped_modifiers_not_arbitrary_substrings(self):
        for query, diagnosis in (
            ("脑梗说话含混", "新发脑梗死"), ("脑梗说话含混", "急性脑梗塞（恢复期）"),
            ("慢阻肺患者气短", "慢性阻塞性肺疾病急性加重"),
            ("慢阻肺患者气短", "慢性阻塞性肺疾病（COPD）"),
            ("慢阻肺患者气短", "慢性阻塞性肺疾病急性加重期（AECOPD）"),
            ("哮喘气短", "支气管哮喘（急性发作期）"),
        ):
            with self.subTest(diagnosis=diagnosis):
                q = plan(query)
                self.assertEqual(evidence_level(q, "", {"西医诊断": diagnosis}), 2)
                self.assertEqual(evidence_level(q, "", {"疾病分型": diagnosis}), 0)
                self.assertEqual(evidence_level(q, "", {"西医诊断": "疑似" + diagnosis}), 0)
                self.assertEqual(evidence_level(q, "", {"西医诊断": diagnosis + "待排"}), 0)
        q = plan("萎缩性胃炎饭后胃胀")
        for label in ("慢性非萎缩性胃炎（轻度）", "新发非萎缩性胃炎", "萎缩性胃炎（非萎缩性胃炎）"):
            self.assertEqual(evidence_level(q, "", {"西医诊断": label}), 0)

    def test_colloquial_complements_do_not_swallow_independent_negation(self):
        for query, concept in (
            ("有痰能够咯出来", "expectoration"), ("走动以后呼吸发紧、气不够", "dyspnea"),
            ("一边手脚软得抬不动", "hemiparesis"), ("半侧胳膊腿发软使不上劲", "hemiparesis"),
            ("胃这里发胀", "bloat"), ("上腹部疼得不舒服", "upperpain"),
        ):
            with self.subTest(query=query):
                self.assertEqual(plan(query)["concept"], concept)
                self.assertIsNone(plan("否认" + query))
        for query in ("有痰不能咯出来", "气短、腰痛", "上腹部不疼", "嗓子里没卡东西", "酸水没有往上冒"):
            self.assertIsNone(plan(query))

    def test_blank_and_future_policy(self):
        self.assertEqual(evidence_level(plan("走几步就喘"), None, None), 0)
        self.assertEqual(evidence_level({**plan("气促"), "version": 999}, "主诉：气促", {}), 0)
