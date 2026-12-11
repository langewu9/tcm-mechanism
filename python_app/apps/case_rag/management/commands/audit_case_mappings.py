"""Audit case mapping coverage on the active reference corpus, without the graph's limits."""

import json
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.case_rag.models import CaseCorpusDocument
from apps.case_rag.services import active_release
from apps.core.services.case_relation_mappings import (
    mapping_knowledge, syndrome_term, treatment_term, visit_relationship_mappings, western_term,
)
from apps.core.services.case_visualization import case_mapping_fields


FIELDS = ("syndrome", "treatment", "tcm_diagnosis", "western_diagnosis")


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


class Coverage:
    def __init__(self):
        self.visits = 0
        self.fields = {field: Counter() for field in FIELDS}
        self.syndrome_pairs = set()
        self.disease_pairs = set()
        self.syndrome_stats = Counter()
        self.disease_stats = Counter()
        self.research = Counter()
        self.rule_hits = Counter()
        self.published = {name for name, source in mapping_knowledge()["sources"].items() if source["kind"] != "draft"}
        self.syndrome_rule_sources = {rule["id"]: rule["source"] for rule in mapping_knowledge()["syndrome_treatment"]}
        self.pending_syndrome_pairs = Counter()

    def add(self, record, mappings):
        self.visits += 1
        for field in FIELDS:
            self.fields[field].update(record[field])
        confirmed = mappings["confirmed"]
        pending = mappings["review"]
        disease_pairs = mappings["diseasePairs"]
        disease_candidates = {(left, right) for left in record["tcm_diagnosis"] for right in record["western_diagnosis"]}
        self.disease_pairs.update(disease_candidates)

        pairs = confirmed + pending
        self.syndrome_pairs.update((pair["syndrome"], pair["treatment"]) for pair in pairs)
        self.pending_syndrome_pairs.update((pair["syndrome"], pair["treatment"]) for pair in pending)
        self.syndrome_stats.update({
            "visitsWithBoth": bool(pairs),
            "pairOccurrences": len(pairs),
            "confirmedOccurrences": len(confirmed),
            "pendingOccurrences": len(pending),
            "visitsWithConfirmed": bool(confirmed),
            "visitsWithPending": bool(pending),
            "priorityReviewOccurrences": sum(pair["status"] == "priority_review" for pair in pending),
        })
        for pair in pairs:
            identifiers = pair["mappingIds"]
            self.rule_hits.update(identifiers)
            if any(self.syndrome_rule_sources[identifier] in self.published for identifier in identifiers):
                self.syndrome_stats["publishedCandidateOccurrences"] += 1
            elif identifiers:
                self.syndrome_stats["draftOnlyCandidateOccurrences"] += 1

        self.disease_stats.update({
            "visitsWithBoth": bool(disease_candidates),
            "pairOccurrences": len(disease_candidates),
            "mappedOccurrences": len(disease_pairs),
            "visitsWithMapping": bool(disease_pairs),
        })
        for pair in disease_pairs:
            self.rule_hits.update(rule["id"] for rule in pair["rules"])
        research = mappings["researchDisease"]
        self.research[research["code"] if research else "no_research_diagnosis"] += 1

    def literature_term_matches(self):
        knowledge = mapping_knowledge()
        rules = knowledge["syndrome_treatment"]
        published_rules = [rule for rule in rules if rule["source"] in self.published]
        disease_rules = knowledge["tcm_western_disease"]
        recognised_tcm = {rule["tcmDiagnosis"] for rule in disease_rules}
        recognised_west = {code for rule in disease_rules for code in rule["westernCodes"]}
        normalizers = {
            "syndrome": syndrome_term,
            "treatment": treatment_term,
            "tcm_diagnosis": lambda label: knowledge["tcmIndex"].get(label),
            "western_diagnosis": lambda label: knowledge["westernIndex"].get(western_term(label)),
        }
        published = {
            "syndrome": {syndrome_term(rule["syndrome"]) for rule in published_rules},
            "treatment": {treatment_term(term) for rule in published_rules for term in rule["treatments"]},
            "tcm_diagnosis": recognised_tcm,
            "western_diagnosis": recognised_west,
        }
        draft = {
            "syndrome": {syndrome_term(rule["syndrome"]) for rule in rules if rule["source"] not in self.published},
            "treatment": {treatment_term(term) for rule in rules if rule["source"] not in self.published
                          for term in rule["treatments"]},
        }
        return {
            field: {
                "published": [term for term in terms if normalizers[field](term) in published[field]],
                "draftOnly": [term for term in terms if normalizers[field](term) in draft.get(field, set())
                              and normalizers[field](term) not in published[field]],
            }
            for field, terms in self.fields.items()
        }

    def as_dict(self):
        syndrome = self.syndrome_stats
        disease = self.disease_stats
        return {
            "visits": self.visits,
            "terms": {name: dict(terms.most_common()) for name, terms in self.fields.items()},
            "uniqueTerms": {name: len(terms) for name, terms in self.fields.items()},
            "literatureTermMatches": self.literature_term_matches(),
            "syndromeTreatment": {
                **syndrome,
                "uniquePairs": len(self.syndrome_pairs),
                "publishedCandidateOccurrences": syndrome["publishedCandidateOccurrences"],
                "draftOnlyCandidateOccurrences": syndrome["draftOnlyCandidateOccurrences"],
                "confirmedRate": ratio(syndrome["confirmedOccurrences"], syndrome["pairOccurrences"]),
                "publishedCandidateRate": ratio(syndrome["publishedCandidateOccurrences"], syndrome["pairOccurrences"]),
            },
            "tcmWesternDisease": {
                **disease,
                "uniquePairs": len(self.disease_pairs),
                "unmappedOccurrences": disease["pairOccurrences"] - disease["mappedOccurrences"],
                "mappingRate": ratio(disease["mappedOccurrences"], disease["pairOccurrences"]),
            },
            "researchDiseaseCounts": dict(self.research),
            "ruleHits": dict(self.rule_hits),
            "mostFrequentPendingSyndromeTreatment": [
                {"syndrome": left, "treatment": right, "occurrences": count}
                for (left, right), count in self.pending_syndrome_pairs.most_common(50)
            ],
        }


class Command(BaseCommand):
    help = "统计当前参考医案库的证治与中西医病名映射覆盖率，按数据分类另列。"

    def add_arguments(self, parser):
        parser.add_argument("--output", type=Path, help="写入 JSON 的路径，省略时输出到终端。")

    def handle(self, *args, **options):
        release = active_release()
        if not release:
            raise CommandError("参考医案库当前没有可用版本。")
        overall = Coverage()
        categories = {}
        rows = CaseCorpusDocument.objects.using("case_rag").filter(release=release).order_by(
            "source_sheet", "source_record_id",
        ).values_list("category", "source_record_id", "structured_data")
        for category, source_record_id, structured in rows.iterator(chunk_size=500):
            record = case_mapping_fields(structured, source_record_id)
            mappings = visit_relationship_mappings(record)
            if category not in categories:
                categories[category] = Coverage()
            categories[category].add(record, mappings)
            overall.add(record, mappings)

        report = {
            "release": release.version,
            "checksumSha256": release.checksum_sha256,
            "mappingVersion": mapping_knowledge()["version"],
            "definition": {
                "terms": "平台图谱实际读取的结构化字段，对原标签按诊次及全库去重，包含待清洗项。",
                "pairOccurrences": "同诊两字段均非空时，每一对不同标签算一次。相同标签对跨诊次重复计数。",
                "publishedCandidateRate": "同诊术语与已发表文献映射匹配且符合病名范围的候选数／证治组合数；条件仍需核对。",
                "confirmedRate": "经本诊资料确认的证治关系数／证治组合数。",
                "literatureTermMatches": "对单个去重标签统计表内写法命中，范围条件或两侧同诊仍须核对。",
                "mappingRate": "同诊明确记载两侧病名并有范畴文献支持的组合数／中西医病名组合数。",
            },
            "all": overall.as_dict(),
            "categories": {category: report.as_dict() for category, report in sorted(categories.items())},
        }
        output = options["output"]
        result = json.dumps(report, ensure_ascii=False, indent=2)
        if output:
            output.write_text(result + "\n", encoding="utf-8")
            self.stdout.write(f"已统计 {overall.visits} 条参考诊次。")
        else:
            self.stdout.write(result)
