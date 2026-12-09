"""Bounded chart-data adapter and private artifact persistence for R output."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db.models import F
from django.db import transaction
from django.utils import timezone

from apps.core.models import AnalysisTask, VisualizationArtifact
from apps.proteomics.models import ProteomicsRowResult


logger = logging.getLogger(__name__)
MAX_ARTIFACT_BYTES = 10 * 1024 * 1024
MAX_R_VIZ_REQUEST_BYTES = 1024 * 1024
FORMAT_MIME_TYPES = {
    "svg": "image/svg+xml",
    "pdf": "application/pdf",
    "png": "image/png",
    "html": "text/html; charset=utf-8",
}
MAX_VOLCANO_POINTS = 5000


class VisualizationInputError(ValueError):
    pass


class VisualizationUnavailable(RuntimeError):
    pass


def build_chart_payload(task: AnalysisTask, chart_key: str) -> dict:
    if task.status != AnalysisTask.Status.SUCCEEDED:
        raise VisualizationInputError("只有已完成的分析任务可以生成图表。")
    if task.task_type == AnalysisTask.TaskType.CASE_VISUALIZATION:
        return _build_case_chart_payload(task, chart_key)
    from .r_analysis_catalog import NEW_CHART_KEYS, build_catalog_payload
    if chart_key in NEW_CHART_KEYS:
        try:
            return build_catalog_payload(task, chart_key)
        except ValueError as exc:
            raise VisualizationInputError(str(exc)) from exc
    result = task.result or {}
    if task.task_type == AnalysisTask.TaskType.NETWORK:
        charts = result.get("charts") or {}
        if chart_key == "overlap":
            summary = result.get("summary") or {}
            if summary.get("unmatchedDiseases") or summary.get("matchedDiseases") == []:
                raise VisualizationInputError("疾病名称尚未匹配，不能把未取得的数据绘制为零交集；请重新查询。")
            if summary.get("matchedHerbs") == [] and not summary.get("matchedFormulas"):
                raise VisualizationInputError("中药或方剂名称尚未匹配，请确认名称后重新查询。")
            if any(summary.get(key) == 0 for key in ("herbTargetCount", "diseaseTargetCount")):
                raise VisualizationInputError("查询已匹配但缺少一侧靶点证据，暂不能绘制交集统计。")
            stages = (result.get("rawLimits") or {}).get("inputRelationsTruncated") or {}
            partial = bool(summary.get("unmatchedHerbs") or summary.get("unresolvedFormulas") or
                (summary.get("diseaseResolution") or {}).get("entitiesTruncated") or
                any(stages.get(key) for key in ("formulaHerbs", "herbCompounds", "compoundTargets", "diseaseTargets")))
            title = "中药—疾病已返回靶点统计" + ("（当前返回子集）" if partial else "")
            rows = charts.get("overlap") or []
            data = [{"label": row.get("name"), "value": row.get("value")} for row in rows]
        elif chart_key in {"components", "pathways"}:
            title = "关联成分靶点数" if chart_key == "components" else "关联通路靶点数"
            rows = charts.get(chart_key) or []
            data = [{"label": row.get("name"), "value": row.get("targets")} for row in rows]
        else:
            raise VisualizationInputError("网络药理任务不支持该图表类型。")
    elif task.task_type == AnalysisTask.TaskType.PROTEOMICS:
        summary = result.get("summary") or {}
        if chart_key == "proteomics_volcano":
            threshold_values = result.get("thresholds") or {}
            log2_fc_threshold = threshold_values.get("log2FcMin")
            p_value_threshold = threshold_values.get("pValueMax")
            if (
                not isinstance(log2_fc_threshold, (int, float))
                or isinstance(log2_fc_threshold, bool)
                or not isinstance(p_value_threshold, (int, float))
                or isinstance(p_value_threshold, bool)
                or not 0 < p_value_threshold <= 1
                or log2_fc_threshold < 0
            ):
                raise VisualizationInputError("分析任务中的火山图筛选阈值无效。")
            eligible_rows = ProteomicsRowResult.objects.filter(
                task=task,
                log2_fold_change__isnull=False,
                p_value__isnull=False,
                p_value__gte=0,
                p_value__lte=1,
            )
            total_count = eligible_rows.count()
            selected_count = eligible_rows.filter(selected=True).count()
            unselected_count = total_count - selected_count
            selected_limit = min(selected_count, MAX_VOLCANO_POINTS // 2)
            unselected_limit = min(unselected_count, MAX_VOLCANO_POINTS - selected_limit)
            selected_limit += min(
                selected_count - selected_limit,
                MAX_VOLCANO_POINTS - selected_limit - unselected_limit,
            )
            unselected_limit = min(unselected_count, MAX_VOLCANO_POINTS - selected_limit)
            selected_rows = list(
                eligible_rows.filter(selected=True)
                .order_by(F("fdr").asc(nulls_last=True), F("p_value").asc(nulls_last=True), "row_index")[:selected_limit]
            )
            unselected_rows = list(
                eligible_rows.filter(selected=False)
                .order_by(F("p_value").asc(nulls_last=True), "row_index")[:unselected_limit]
            )
            plotted_rows = [*selected_rows, *unselected_rows]
            data = [{
                "label": (row.normalized_symbol or row.original_label or f"行 {row.row_index + 1}")[:120],
                "log2FoldChange": row.log2_fold_change,
                "pValue": row.p_value,
                "fdr": row.fdr,
                "selected": row.selected,
            } for row in plotted_rows]
            if not data:
                raise VisualizationInputError("本次分析没有同时包含有效 log2FC 和 P 值的行，无法生成火山图。")
            title = "差异蛋白火山图"
            subtitle = (
                f"筛选阈值：|log2FC| ≥ {log2_fc_threshold:g}，P ≤ {p_value_threshold:g}；"
                f"展示 {len(data)}/{total_count} 条有效统计结果"
            )
            if len(data) < total_count:
                subtitle += "（按筛选状态与显著性排序截取）"
        elif chart_key == "proteomics_summary":
            title = "蛋白组学分析概览"
            keys = ["selectedRowCount", "normalizedCount", "databaseMappedCount", "unmappedCount", "candidateOverlapCount", "pathwayCount"]
            labels = ["筛选行", "标准化", "本地映射", "未映射", "候选交集", "通路"]
            data = [
                {"label": label, "value": summary[key]}
                for key, label in zip(keys, labels)
                if isinstance(summary.get(key), (int, float)) and not isinstance(summary.get(key), bool)
            ]
        elif chart_key == "proteomics_top_nodes":
            title = "本地通路网络连接度"
            data = [
                {"label": row.get("symbol"), "value": row.get("degree")}
                for row in result.get("topNodes", [])[:30]
                if isinstance(row.get("degree"), (int, float)) and not isinstance(row.get("degree"), bool)
            ]
        elif chart_key == "proteomics_go_kegg_enrichment":
            enrichment = result.get("externalGProfiler") or {}
            if enrichment.get("status") != "succeeded":
                raise VisualizationInputError("GO/KEGG 富集没有可绘制的成功结果。")
            title = "GO / KEGG 功能富集"
            source_version = enrichment.get("sourceVersion")
            if isinstance(source_version, str):
                source_version = "".join(character for character in source_version if character.isprintable()).strip()[:120]
            else:
                source_version = ""
            terms = enrichment.get("terms") or []
            allowed_sources = {"GO:BP", "GO:CC", "GO:MF", "KEGG"}
            data = []
            for term in terms:
                if not isinstance(term, dict) or term.get("source") not in allowed_sources:
                    continue
                label = term.get("name")
                gene_ratio = term.get("geneRatio")
                adjusted_p_value = term.get("adjustedPValue")
                intersection_size = term.get("intersectionSize")
                if (
                    not isinstance(label, str)
                    or not label.strip()
                    or not isinstance(gene_ratio, (int, float))
                    or isinstance(gene_ratio, bool)
                    or not 0 <= gene_ratio <= 1
                    or not isinstance(adjusted_p_value, (int, float))
                    or isinstance(adjusted_p_value, bool)
                    or not 0 < adjusted_p_value <= 0.05
                    or not isinstance(intersection_size, int)
                    or isinstance(intersection_size, bool)
                    or intersection_size < 1
                ):
                    continue
                data.append({
                    "label": label.strip()[:140],
                    "source": term["source"],
                    "geneRatio": gene_ratio,
                    "adjustedPValue": adjusted_p_value,
                    "intersectionSize": intersection_size,
                })
                if len(data) == 100:
                    break
            if not data:
                raise VisualizationInputError("GO/KEGG 结果中没有符合绘图要求的富集条目。")
        else:
            raise VisualizationInputError("蛋白组学任务不支持该图表类型。")
    else:
        raise VisualizationInputError("当前任务类型没有已支持的 R 图表。")

    max_points = MAX_VOLCANO_POINTS if chart_key == "proteomics_volcano" else 100
    if not 1 <= len(data) <= max_points:
        raise VisualizationInputError("该结果没有可供绘图的数据，或数据点超过上限。")
    if chart_key == "proteomics_go_kegg_enrichment":
        payload = {
            "chartType": "enrichment_bubble",
            "title": title,
            "subtitle": f"g:Profiler {source_version or '版本未返回'} · Homo sapiens · FDR ≤ 0.05",
            "xLabel": "GeneRatio",
            "colorLabel": "−log10(FDR)",
            "data": data,
        }
    elif chart_key == "proteomics_volcano":
        payload = {
            "chartType": "volcano",
            "title": title,
            "subtitle": subtitle,
            "xLabel": "log2 Fold Change",
            "yLabel": "−log10(P 值)",
            "thresholds": {
                "log2FoldChange": log2_fc_threshold,
                "pValue": p_value_threshold,
            },
            "data": data,
        }
    else:
        if any(not isinstance(item.get("label"), str) or not isinstance(item.get("value"), (int, float)) for item in data):
            raise VisualizationInputError("分析结果中的图表数据格式无效。")
        payload = {"chartType": "bar", "title": title, "yLabel": "数量", "data": data}
    def with_input_hash(chart_payload):
        canonical = json.dumps(chart_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        hashed_payload = {**chart_payload, "inputSha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest()}
        request_bytes = json.dumps(hashed_payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return hashed_payload, len(request_bytes)

    payload, request_size = with_input_hash(payload)
    if request_size > MAX_R_VIZ_REQUEST_BYTES and chart_key == "proteomics_volcano":
        original_data = payload["data"]
        low, high = 1, len(original_data)
        best_payload = None
        while low <= high:
            count = (low + high) // 2
            candidate = {
                **payload,
                "data": original_data[:count],
                "subtitle": f"{subtitle}；受请求大小限制绘制 {count}/{total_count} 条",
            }
            candidate.pop("inputSha256", None)
            candidate, candidate_size = with_input_hash(candidate)
            if candidate_size <= MAX_R_VIZ_REQUEST_BYTES:
                best_payload = candidate
                low = count + 1
            else:
                high = count - 1
        if best_payload is None:
            raise VisualizationInputError("火山图数据超过 R 服务请求大小限制，无法安全生成图表。")
        payload = best_payload
    elif request_size > MAX_R_VIZ_REQUEST_BYTES:
        raise VisualizationInputError("图表数据超过 R 服务请求大小限制，无法安全生成图表。")
    return payload


def _build_case_chart_payload(task: AnalysisTask, chart_key: str) -> dict:
    result = task.result or {}
    charts = result.get("charts") or {}
    source = result.get("source") or {}
    source_label = source.get("label") or "医案记录"
    version = source.get("version")
    provenance = f"{source_label}{' · ' + version if version else ''}"
    scope = result.get("visitScope", {}).get("label") or "全部诊次"
    if chart_key == "case_frequency":
        rows = charts.get(chart_key) or []
        data = [
            {"label": row.get("label"), "value": row.get("value")}
            for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("label"), str)
            and isinstance(row.get("value"), int)
            and not isinstance(row.get("value"), bool)
            and row["value"] >= 0
        ]
        if not data or len(data) > 50:
            raise VisualizationInputError("频数结果为空或超过 R 图表点数限制。")
        payload = {
            "chartType": "bar",
            "title": f"{result.get('field', {}).get('label', '医案字段')}频数",
            "subtitle": f"{provenance} · {scope} · 有效记录 n={result.get('validRecordCount', 0)} · 同一记录内去重",
            "yLabel": "包含该条目的记录数",
            "caseFrequency": True,
            "data": data,
        }
    elif chart_key == "case_association":
        graph = charts.get(chart_key) or {}
        nodes, edges = graph.get("nodes") or [], graph.get("edges") or []
        if not (2 <= len(nodes) <= 48 and 1 <= len(edges) <= 100):
            raise VisualizationInputError("当前阈值下没有可绘制的药物关联规则。")
        payload = {
            "chartType": "network",
            "title": "中药共现关联规则网络",
            "subtitle": f"{provenance} · 有效记录 n={result.get('validRecordCount', 0)} · 连线方向为规则前项→后项",
            "layout": "circular",
            "directed": True,
            "data": nodes,
            "edges": edges,
        }
    elif chart_key in {"case_cluster_dendrogram", "case_cluster_3d", "case_similarity"}:
        graph = charts.get("case_cluster_dendrogram") or {}
        terms = result.get("terms") or []
        case_count = graph.get("caseCount")
        cluster_count = graph.get("clusterCount")
        if not (2 <= len(terms) <= 18 and isinstance(case_count, int) and 2 <= case_count <= 5000
                and isinstance(cluster_count, int) and 2 <= cluster_count <= len(terms)):
            raise VisualizationInputError("聚类结果不完整或超过 R 图表限制。")
        if chart_key == "case_cluster_3d" and len({tuple(term["caseIndices"]) for term in terms}) < 4:
            raise VisualizationInputError("三维投影需要至少四组不同的用药共现向量。")
        kind, title = {
            "case_cluster_dendrogram": ("case_dendrogram", "诊次记录中药共现层次聚类"),
            "case_cluster_3d": ("case_mds3d", "药物共现相似度 · 三维投影"),
            "case_similarity": ("case_similarity", "中药共现相似度热图"),
        }[chart_key]
        payload = {
            "chartType": kind,
            "title": title,
            "subtitle": f"{provenance} · {scope} · 中药 {len(terms)} 项 · n={case_count} · Jaccard 距离",
            "caseCount": case_count,
            "clusterCount": cluster_count,
            "terms": terms,
        }
    elif chart_key in {"case_rule_network", "case_rule_matrix"}:
        rules = (result.get("rules") or [])[:18 if chart_key == "case_rule_matrix" else 24]
        if not rules:
            raise VisualizationInputError("当前阈值下没有可绘制的中药关联规则。")
        payload = {"chartType": chart_key,
                   "title": "中药关联规则网络" if chart_key == "case_rule_network" else "中药关联规则指标热图",
                   "subtitle": f"{provenance} · {scope} · 有效诊次 {result['validRecordCount']} · 按提升度等排序展示前 {len(rules)} 条",
                   "data": [{"label": f"{row['antecedent']} → {row['consequent']}",
                             "antecedent": row["antecedent"], "consequent": row["consequent"],
                             "support": row["support"], "confidence": row["confidence"], "lift": row["lift"],
                             "value": row["caseCount"]} for row in rules]}
    elif chart_key == "case_rule_bubble":
        rules = charts.get(chart_key) or result.get("rules", [])[:80]
        if not rules:
            raise VisualizationInputError("没有可绘制的规则。")
        payload = {"chartType": "case_rules", "title": "中药关联规则 · 支持度与置信度",
                   "subtitle": f"{provenance} · {scope} · 有效事务 n={result['validRecordCount']} · 按提升度排序，展示前 {len(rules)} 条",
                   "data": [{"label": f"{row['antecedent']} → {row['consequent']}", "support": row["support"],
                             "confidence": row["confidence"], "lift": row["lift"], "value": row["caseCount"]}
                            for row in rules]}
    elif chart_key in {"case_herb_heatmap", "case_syndrome_heatmap", "case_visit_syndrome"}:
        grid = charts.get(chart_key)
        if not grid:
            raise VisualizationInputError("当前结果没有可绘制的共现矩阵。")
        title = {"case_herb_heatmap": "高频中药共现热图", "case_syndrome_heatmap": "证候与中药共现热图",
                 "case_visit_syndrome": "各诊次组的证候登记分布"}[chart_key]
        metric = "组内证候有效诊次为分母 · 各组病例构成可不同" if chart_key == "case_visit_syndrome" else "同一诊次内计数"
        payload = {"chartType": "case_heatmap", "title": title, "view3D": chart_key != "case_visit_syndrome",
                   "subtitle": f"{provenance} · {scope} · {metric}", **grid}
    elif chart_key == "case_syndrome_herb_sankey":
        grid = charts.get("case_syndrome_heatmap") or {}
        herbs, syndromes = set(grid.get("xLabels", [])[:8]), set(grid.get("yLabels", [])[:8])
        links = [{"source": row["y"], "target": row["x"], "value": row["value"]}
                 for row in grid.get("data", []) if row["x"] in herbs and row["y"] in syndromes and row["value"] > 0]
        if not links:
            raise VisualizationInputError("没有可绘制的证候与中药同诊组合。")
        total = sum(link["value"] for link in links)
        payload = {"chartType": "case_sankey", "title": "证候 × 中药 · 同诊共现",
                   "subtitle": f"{provenance} · {scope} · 展示前八类证候与前八味中药间的 {total} 次配对登记",
                   "fromLabel": "证候", "toLabel": "中药", "total": total, "unit": "同诊配对次数", "data": links}
    elif chart_key in {"case_visit_sankey_12", "case_visit_sankey_23", "case_visit_sankey_34"}:
        flow = charts.get(chart_key)
        if not flow:
            raise VisualizationInputError("没有同时登记这两次诊次证候的可配对病例组。")
        payload = {"chartType": "case_sankey", "title": f"{flow['fromLabel']} → {flow['toLabel']} · 证候组合流向",
                   "subtitle": f"{provenance} · 纳入 {flow['groupCount']} 个病例组 · 两诊俱全，但证候不可用或诊次重复的病例组 {flow['excludedGroupCount']} 个",
                   "total": flow["groupCount"], "unit": "病例组数", **flow}
    elif chart_key == "case_clinical_network" or chart_key.startswith("cg_"):
        if chart_key.startswith("cg_"):
            from .case_research_charts import case_graph_neighborhood

            if result.get("view") != "relations":
                raise VisualizationInputError("本任务没有可查看的知识图谱。")
            graph = case_graph_neighborhood(result, chart_key.removeprefix("cg_").replace("-", ":", 1))
            if not graph or not graph["edges"]:
                raise VisualizationInputError("当前实体没有可绘制的登记关系。")
            title = f"{graph['focusLabel']} · 来源关系"
            subtitle = f"{provenance} · 展示 {len(graph['edges'])}/{graph['totalEdges']} 条登记关系 · 来源见医案证据表"
        else:
            graph = charts.get(chart_key)
            if not graph or not graph["edges"]:
                raise VisualizationInputError("当前结果没有可绘制的病证方药关系。")
            title = "病名—证候—方剂—中药分层图"
            subtitle = f"{provenance} · {scope} · 边粗表示同诊共现次数 · 展示各层高频关系"
        payload = {"chartType": "network", "title": title, "subtitle": subtitle, "layout": "layered",
                   "caseGraph": True, "caseGraphWeighted": graph["weighted"], "layerOrder": graph["layerOrder"],
                   "data": graph["nodes"], "edges": graph["edges"]}
    else:
        raise VisualizationInputError("医案可视化任务不支持该图表类型。")
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    payload["inputSha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    request_bytes = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(request_bytes) > MAX_R_VIZ_REQUEST_BYTES:
        raise VisualizationInputError("医案作图数据超过 R 服务请求上限，请减少聚类条目数后重试。")
    return payload


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _request_r_visualization(payload: dict) -> dict:
    base_url = settings.R_VIZ_BASE_URL.rstrip("/")
    token = settings.R_VIZ_API_TOKEN
    if not base_url or not token:
        raise VisualizationUnavailable("R 图表服务尚未配置。")
    try:
        request = urllib.request.Request(
            f"{base_url}/render",
            data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(request, timeout=90) as response:
            body = response.read(settings.R_VIZ_MAX_RESPONSE_BYTES + 1)
        if len(body) > settings.R_VIZ_MAX_RESPONSE_BYTES:
            raise VisualizationUnavailable("R 图表服务返回内容超过大小限制。")
        result = json.loads(body)
    except VisualizationUnavailable:
        raise
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.warning("R visualization service request failed: %s", type(exc).__name__)
        raise VisualizationUnavailable("R 图表服务暂不可用，请稍后重试。") from exc
    if not isinstance(result, dict) or result.get("inputSha256") != payload["inputSha256"]:
        raise VisualizationUnavailable("R 图表服务返回结果与当前输入不匹配。")
    return result


def execute_visualization_task(task: AnalysisTask) -> dict:
    if task.task_type != AnalysisTask.TaskType.VISUALIZATION:
        raise VisualizationInputError("任务类型不是 R 图表任务。")
    parent_id = task.input_parameters.get("parentTaskId")
    chart_key = task.input_parameters.get("chartKey")
    if task.parent_task_id is not None and task.parent_task_id != parent_id:
        raise VisualizationInputError("图表任务的来源关联不一致，请重新创建图表任务。")
    parent = AnalysisTask.objects.get(pk=parent_id, owner_id=task.owner_id)
    payload = build_chart_payload(parent, chart_key)
    if payload["inputSha256"] != task.input_parameters.get("inputSha256"):
        raise VisualizationInputError("原分析结果已变化，请重新创建图表任务。")
    result = _request_r_visualization(payload)
    artifacts = result.get("artifacts")
    if result.get("rendererVersion") is None or not isinstance(artifacts, list):
        raise VisualizationUnavailable("R 图表服务返回结果格式无效。")
    artifact_by_format = {item.get("format"): item for item in artifacts if isinstance(item, dict)}
    if set(artifact_by_format) != set(FORMAT_MIME_TYPES):
        raise VisualizationUnavailable("R 图表服务没有返回完整的图表文件集。")

    saved_paths = []
    manifests = []
    try:
        with transaction.atomic():
            task.source_releases.set(parent.source_releases.all())
            for file_format, mime_type in FORMAT_MIME_TYPES.items():
                output = artifact_by_format[file_format]
                if output.get("mimeType") != mime_type or not isinstance(output.get("bytesBase64"), str):
                    raise VisualizationUnavailable("R 图表服务返回文件类型无效。")
                try:
                    content = base64.b64decode(output["bytesBase64"], validate=True)
                except (ValueError, base64.binascii.Error) as exc:
                    raise VisualizationUnavailable("R 图表服务返回的文件编码无效。") from exc
                if not content or len(content) > MAX_ARTIFACT_BYTES:
                    raise VisualizationUnavailable("R 图表服务返回的单个文件超过大小限制。")
                filename = f"task-{parent.pk}-{chart_key}-{payload['inputSha256'][:12]}.{file_format}"
                storage_key = f"analysis-artifacts/{task.owner_id}/{parent.pk}/{task.pk}/{filename}"
                saved_key = default_storage.save(storage_key, ContentFile(content))
                saved_paths.append(saved_key)
                artifact = VisualizationArtifact.objects.create(
                    task=parent,
                    render_task=task,
                    owner=task.owner,
                    chart_key=chart_key,
                    file_format=file_format,
                    filename=filename,
                    mime_type=mime_type,
                    storage_key=saved_key,
                    content_sha256=hashlib.sha256(content).hexdigest(),
                    input_sha256=payload["inputSha256"],
                    byte_size=len(content),
                    renderer_version=str(result["rendererVersion"])[:80],
                )
                manifests.append({
                    "id": artifact.pk,
                    "format": artifact.file_format,
                    "filename": artifact.filename,
                    "mimeType": artifact.mime_type,
                    "sha256": artifact.content_sha256,
                    "byteSize": artifact.byte_size,
                    "rendererVersion": artifact.renderer_version,
                    "downloadUrl": f"/api/v1/research/analysis-artifacts/{artifact.pk}/download/",
                })
    except Exception:
        for storage_key in saved_paths:
            default_storage.delete(storage_key)
        raise

    return {
        "status": AnalysisTask.Status.SUCCEEDED,
        "taskId": task.pk,
        "parentTaskId": parent.pk,
        "chartKey": chart_key,
        "inputSha256": payload["inputSha256"],
        "rendererVersion": result["rendererVersion"],
        "artifacts": manifests,
    }


@transaction.atomic
def queue_visualization(*, parent_task: AnalysisTask, user, chart_key: str) -> tuple[AnalysisTask, bool]:
    parent_task = AnalysisTask.objects.select_for_update().get(pk=parent_task.pk)
    payload = build_chart_payload(parent_task, chart_key)
    existing = AnalysisTask.objects.filter(
        owner=parent_task.owner,
        parent_task=parent_task,
        task_type=AnalysisTask.TaskType.VISUALIZATION,
        input_parameters__parentTaskId=parent_task.pk,
        input_parameters__chartKey=chart_key,
        input_parameters__inputSha256=payload["inputSha256"],
        status__in=[AnalysisTask.Status.QUEUED, AnalysisTask.Status.RUNNING, AnalysisTask.Status.SUCCEEDED],
    ).first()
    if existing:
        return existing, False
    with transaction.atomic():
        job = AnalysisTask.objects.create(
            owner=parent_task.owner,
            created_by=user,
            task_type=AnalysisTask.TaskType.VISUALIZATION,
            status=AnalysisTask.Status.QUEUED,
            dataset=parent_task.dataset,
            medical_case=parent_task.medical_case,
            parent_task=parent_task,
            input_parameters={
                "analysisKind": "r_visualization",
                "parentTaskId": parent_task.pk,
                "chartKey": chart_key,
                "inputSha256": payload["inputSha256"],
            },
        )
        job.source_releases.set(parent_task.source_releases.all())
    return job, True
