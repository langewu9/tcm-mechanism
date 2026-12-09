"""Append a de-identified, visit-level pulmonary fibrosis workbook release."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.case_rag.models import CaseCorpusDocument, RagCorpusRelease
from apps.case_rag.services import CORPUS_SLUG, active_release
from .import_case_rag import _canonical_json, _cell_text, _file_sha256
from .extend_case_rag import DOCUMENT_FIELDS


DATABASE_ALIAS = "case_rag"
SHEET_NAME = "实体模板"
CATEGORY = CaseCorpusDocument.Category.FIBROSIS_TEST
CORPUS_NAME = "中医参考医案库（含肺纤维化专题）"
PII_HEADERS = {"就诊编号", "姓名", "职业", "住址", "就诊时间"}
CLINICAL_HEADERS = (
    "诊次", "性别", "年龄", "主诉", "现病史", "既往史", "舌象", "脉象",
    "体格检查", "辅助检查", "西医诊断依据", "西医病名", "中医诊断依据", "中医病名",
    "证型", "治法治则", "处方", "方药（含剂量）", "煎服法", "其他治法", "医嘱", "预后", "按语点评",
)
REQUIRED_HEADERS = PII_HEADERS | {"来源", *CLINICAL_HEADERS}
VISIT_STAGE_PATTERN = re.compile(r"^(?:[一二三四五六七八九]|十[一二三四五六七八九]?|[二三四五六七八九]十[一二三四五六七八九]?)诊$")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_text(value, redactions: list[str]) -> str:
    text = _cell_text(value)
    if not text:
        return ""
    for secret in redactions:
        if secret:
            text = text.replace(secret, "")
    return re.sub(r"\s+", " ", text).strip(" \t\r\n，,；;：:")


def _make_document(*, values, headers, row_number, workbook_name, checksum, redactions):
    row = {}
    for index, header in enumerate(headers):
        if not header or header in PII_HEADERS or header == "来源":
            continue
        if header in CLINICAL_HEADERS and index < len(values):
            # The visit-stage label is structural metadata, not patient content.
            # Keep it intact: a patient's name or visit ID can coincidentally
            # contain the same short text and must not erase the stage label.
            row[header] = _safe_text(values[index], []) if header == "诊次" else _safe_text(values[index], redactions)

    source_index = headers.index("来源")
    raw_group = _cell_text(values[source_index]) if source_index < len(values) else ""
    if not raw_group:
        raise CommandError(f"第 {row_number} 行缺少来源组，无法保留复诊归组。")
    group_id = f"PF-{_digest(f'{checksum}:{raw_group}')[:16]}"
    stage = row.get("诊次", "")
    if not VISIT_STAGE_PATTERN.fullmatch(stage):
        raise CommandError(f"第 {row_number} 行诊次格式异常，未导入。")
    clinical = {key: row.get(key) or None for key in CLINICAL_HEADERS}
    clinical["病例组（去标识）"] = group_id
    clinical_text = "\n".join(f"{key}：{value}" for key, value in row.items() if value)
    if not clinical_text:
        raise CommandError(f"第 {row_number} 行没有可导入的结构化临床内容。")
    source_record_id = f"fibrosis:{checksum[:12]}:{row_number:04d}"
    title = f"肺纤维化专题 · 诊次记录 {row_number - 1:03d}"
    payload = {
        "source_record_id": source_record_id,
        "source_sheet": SHEET_NAME,
        "source_workbook": workbook_name,
        "source_workbook_sha256": checksum,
        "category": CATEGORY,
        "title": title,
        "source_reference": "肺纤维化医案全量抽取（来源组已去标识）",
        "source_link": "",
        "source_doctor": "",
        "original_text": clinical_text,
        "structured_data": clinical,
        "search_text": "\n".join(("肺纤维化", "间质性肺病", clinical_text)),
        "extraction_status": "按诊次结构导入；姓名、职业、住址、就诊编号和就诊时间不入库；每条为一次诊次，复诊可能来自同一病例组",
    }
    payload["content_sha256"] = _digest(_canonical_json(payload))
    return payload, group_id, stage


class Command(BaseCommand):
    help = "将肺纤维化诊次复核表去标识后，作为独立分类追加到新的医案库版本。"

    def add_arguments(self, parser):
        parser.add_argument("workbook", type=Path)
        parser.add_argument("--expected-base-release-id", type=int, default=3)
        parser.add_argument("--expected-base-count", type=int, default=4500)
        parser.add_argument("--expected-visits", type=int, default=875)
        parser.add_argument("--expected-sources", type=int, default=307)
        parser.add_argument("--expected-total", type=int, default=5375)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        path = options["workbook"].expanduser().resolve()
        if not path.is_file() or path.suffix.lower() != ".xlsx":
            raise CommandError("请提供存在的 .xlsx 工作簿路径。")
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise CommandError("缺少 openpyxl；请先安装 python_app/requirements.txt。") from exc

        checksum = _file_sha256(path)
        workbook = load_workbook(path, read_only=True, data_only=True)
        incoming = []
        counts = Counter()
        group_ids = set()
        first_visits = 0
        field_coverage = Counter()
        try:
            if SHEET_NAME not in workbook.sheetnames:
                raise CommandError(f"工作簿缺少工作表“{SHEET_NAME}”。")
            rows = workbook[SHEET_NAME].iter_rows(values_only=True)
            headers = [_cell_text(value) for value in next(rows, ())]
            missing = REQUIRED_HEADERS.difference(headers)
            if missing:
                raise CommandError(f"表头缺少必要字段：{', '.join(sorted(missing))}。")
            if headers.count("就诊时间") != 2:
                raise CommandError("复核表应含两个“就诊时间”列；表结构已变化，停止导入。")
            names = set()
            addresses = set()
            visit_ids = set()
            date_values = set()
            for values in rows:
                by_index = {header: index for index, header in enumerate(headers)}
                if not any(_cell_text(value) for value in values):
                    continue
                for header, bucket in (("姓名", names), ("住址", addresses), ("就诊编号", visit_ids)):
                    value = _cell_text(values[by_index[header]]) if by_index[header] < len(values) else ""
                    if value:
                        bucket.add(value)
                for index, header in enumerate(headers):
                    if header == "就诊时间" and index < len(values):
                        value = _cell_text(values[index])
                        if value:
                            date_values.add(value)
            name_placeholders = {"未提及", "未说明", "不详", "未知", "无", "nan", "none"}
            redactions = sorted(
                {value for value in names if len(value) >= 2 and value.casefold() not in name_placeholders}
                | {value for value in addresses if len(value) >= 5}
                | {value for value in visit_ids if len(value) >= 4}
                | date_values,
                key=lambda value: (-len(value), value),
            )
            rows = workbook[SHEET_NAME].iter_rows(values_only=True)
            next(rows, None)
            row_number = 2
            for values in rows:
                if not any(_cell_text(value) for value in values):
                    row_number += 1
                    continue
                payload, group_id, stage = _make_document(
                    values=values, headers=headers, row_number=row_number,
                    workbook_name=path.name, checksum=checksum, redactions=redactions,
                )
                incoming.append(payload)
                group_ids.add(group_id)
                counts[stage] += 1
                if stage == "一诊":
                    first_visits += 1
                for key in CLINICAL_HEADERS:
                    if payload["structured_data"].get(key):
                        field_coverage[key] += 1
                row_number += 1
        finally:
            workbook.close()

        if len(incoming) != options["expected_visits"]:
            raise CommandError(f"预期 {options['expected_visits']} 条诊次记录，实际 {len(incoming)} 条。")
        if len(group_ids) != options["expected_sources"]:
            raise CommandError(f"预期 {options['expected_sources']} 个来源组，实际 {len(group_ids)} 个。")
        if first_visits != len(group_ids):
            raise CommandError("初诊数与去标识来源组数不一致，未导入。")
        if len({item["source_record_id"] for item in incoming}) != len(incoming):
            raise CommandError("诊次记录标识重复，未导入。")

        active = active_release()
        if active is None:
            raise CommandError("当前没有启用的基础医案库。")
        prior_test_release = active.metadata.get("importer") in {
            "case-rag-fibrosis-visits-v1", "case-rag-fibrosis-visits-v2", "case-rag-fibrosis-visits-v3",
        }
        inherited_previous_groups = False
        if prior_test_release:
            base_id = active.metadata.get("baseReleaseId")
            base = RagCorpusRelease.objects.using(DATABASE_ALIAS).filter(pk=base_id).first()
            if base is None:
                raise CommandError("当前试验版本指向的基础版本不存在，未重建。")

            # Keep the de-identified source-group identity stable when a revised workbook
            # changes clinical text and therefore its file checksum. The previous release
            # stores only row-numbered record IDs and hashed group IDs, so this mapping
            # does not expose or persist the workbook's source identifiers.
            previous_groups = {}
            previous_rows = CaseCorpusDocument.objects.using(DATABASE_ALIAS).filter(
                release=active, source_record_id__startswith="fibrosis:",
            ).values_list("source_record_id", "structured_data")
            for previous_record_id, structured_data in previous_rows:
                try:
                    row_number = int(previous_record_id.rsplit(":", 1)[1])
                except (IndexError, ValueError):
                    raise CommandError("当前肺纤维化版本的诊次编号无法映射，未重建。")
                group_id = (structured_data or {}).get("病例组（去标识）")
                if not group_id or row_number in previous_groups:
                    raise CommandError("当前肺纤维化版本的来源组映射不完整，未重建。")
                previous_groups[row_number] = group_id
            incoming_rows = {}
            for item in incoming:
                try:
                    row_number = int(item["source_record_id"].rsplit(":", 1)[1])
                except (IndexError, ValueError):
                    raise CommandError("新工作簿的诊次编号无法映射，未导入。")
                incoming_rows[row_number] = item
            if set(previous_groups) == set(incoming_rows) and len(incoming_rows) == len(incoming):
                inherited_previous_groups = True
                group_ids = set()
                for row_number, item in incoming_rows.items():
                    item["structured_data"]["病例组（去标识）"] = previous_groups[row_number]
                    content = {key: value for key, value in item.items() if key != "content_sha256"}
                    item["content_sha256"] = _digest(_canonical_json(content))
                    group_ids.add(previous_groups[row_number])
                if len(group_ids) != options["expected_sources"]:
                    raise CommandError("继承后的来源组数量与预期不符，未导入。")
            # A full replacement can add or remove visit rows. Its groups have
            # already been hashed from this workbook's source values above;
            # never guess cross-version group identity from row numbers.
        else:
            base = active
        actual_base_count = CaseCorpusDocument.objects.using(DATABASE_ALIAS).filter(release=base).count()
        if actual_base_count != base.record_count:
            raise CommandError("基础语料版本声明数与数据库实际记录数不一致，未导入。")

        existing_active = active.metadata.get("importer") == "case-rag-fibrosis-visits-v3" and active.metadata.get("sourceChecksumSha256") == checksum
        if existing_active:
            result = {"releaseId": active.pk, "version": active.version, "recordCount": active.record_count,
                      "alreadyImported": True, "active": True, "dryRun": options["dry_run"]}
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
            return

        if base.pk != options["expected_base_release_id"] or actual_base_count != options["expected_base_count"]:
            raise CommandError(
                f"当前基础版本为 ID {base.pk}、{actual_base_count} 条；预期 ID {options['expected_base_release_id']}、{options['expected_base_count']} 条。请重新核对后再运行。"
            )

        documents = list(
            CaseCorpusDocument.objects.using(DATABASE_ALIAS).filter(release=base)
            .exclude(category=CATEGORY).values(*DOCUMENT_FIELDS)
        )
        if len(documents) + len(incoming) != options["expected_total"]:
            raise CommandError(
                f"合并后预期 {options['expected_total']} 条，实际 {len(documents) + len(incoming)} 条。"
            )
        for document in documents:
            document["source_workbook"] = document["source_workbook"] or base.workbook_name
            document["source_workbook_sha256"] = document["source_workbook_sha256"] or base.checksum_sha256
        all_documents = documents + incoming
        manifest = sorted({(item["source_workbook"], item["source_workbook_sha256"]) for item in all_documents})
        digest = _digest(_canonical_json({
            "baseReleaseId": base.pk,
            "baseChecksumSha256": base.checksum_sha256,
            "sourceChecksumSha256": checksum,
            "records": sorted((item["source_record_id"], item["content_sha256"]) for item in all_documents),
        }))
        version = f"sha256-{digest[:16]}-fibrosis-visits-v3"
        category_counts = dict(Counter(item["category"] for item in all_documents))
        result = {
            "baseReleaseId": base.pk, "baseVersion": base.version,
            "version": version, "checksumSha256": digest,
            "sourceChecksumSha256": checksum, "sourceCount": len(group_ids),
            "visitRecordCount": len(incoming), "firstVisitCount": first_visits,
            "visitStageCounts": dict(counts), "recordCount": len(all_documents),
            "categoryCounts": category_counts, "fieldCoverage": dict(field_coverage),
            "dryRun": options["dry_run"],
        }
        if options["dry_run"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
            return

        with transaction.atomic(using=DATABASE_ALIAS):
            current = RagCorpusRelease.objects.using(DATABASE_ALIAS).select_for_update().filter(
                corpus_slug=CORPUS_SLUG, is_active=True,
            ).order_by("-created_at", "-pk").first()
            locked_base = RagCorpusRelease.objects.using(DATABASE_ALIAS).select_for_update().filter(pk=base.pk).first()
            if current is None or current.pk != active.pk or locked_base is None:
                raise CommandError("当前版本或基础版本在导入期间发生变化，事务已取消。")
            release = RagCorpusRelease.objects.using(DATABASE_ALIAS).filter(
                corpus_slug=CORPUS_SLUG, version=version,
            ).first()
            if release:
                stored_count = CaseCorpusDocument.objects.using(DATABASE_ALIAS).filter(release=release).count()
                if release.checksum_sha256 != digest or stored_count != len(all_documents):
                    raise CommandError("同一版本号的校验值或记录数量不同，未切换版本。")
                raise CommandError("目标版本已存在但不是当前版本；为防止回退数据，未自动切换。")
            release = RagCorpusRelease.objects.using(DATABASE_ALIAS).create(
                corpus_slug=CORPUS_SLUG, name=CORPUS_NAME, version=version,
                workbook_name=f"基础医案库 + {path.name}", checksum_sha256=digest,
                record_count=len(all_documents), is_active=False,
                metadata={
                    "importer": "case-rag-fibrosis-visits-v3",
                    "baseReleaseId": base.pk, "baseVersion": base.version,
                    "replacesReleaseId": active.pk if active.pk != base.pk else None,
                    "baseChecksumSha256": base.checksum_sha256,
                    "sourceWorkbook": path.name, "sourceChecksumSha256": checksum,
                    "herbNamesNormalized": True,
                    "stableSourceGroupsInheritedFromReleaseId": active.pk if inherited_previous_groups else None,
                    "visitRecordCount": len(incoming), "sourceGroupCount": len(group_ids),
                    "firstVisitCount": first_visits, "visitStageCounts": dict(counts),
                    "categoryCounts": category_counts,
                    "fieldCoverage": dict(field_coverage),
                    "sourceManifest": [
                        {"workbook": name, "checksumSha256": source_hash}
                        for name, source_hash in manifest
                    ],
                    "privacy": "姓名、职业、住址、就诊编号及就诊时间未入库；来源组使用不可逆哈希。",
                    "analysisUnit": "每条记录为一次诊次；复诊可能来自同一病例组。",
                },
            )
            CaseCorpusDocument.objects.using(DATABASE_ALIAS).bulk_create(
                [CaseCorpusDocument(release=release, **item) for item in all_documents],
                batch_size=200,
            )
            RagCorpusRelease.objects.using(DATABASE_ALIAS).filter(
                corpus_slug=CORPUS_SLUG,
            ).exclude(pk=release.pk).update(is_active=False)
            release.is_active = True
            release.save(using=DATABASE_ALIAS, update_fields=["is_active"])
            result["releaseId"] = release.pk
            result["alreadyImported"] = False
            result["active"] = True
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
