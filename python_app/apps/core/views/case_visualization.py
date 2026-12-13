from itertools import chain
from json import JSONEncoder

from django.db import DatabaseError, transaction
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.http import StreamingHttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.case_rag.models import CaseCorpusDocument
from apps.case_rag.services import serialize_document
from apps.core.models import AnalysisTask, MedicalCase, SensitiveAccessEvent
from apps.core.serializers import AnalysisTaskSerializer
from apps.core.services.access_audit import MAX_ACCESS_REFERENCES, mark_sensitive_access
from apps.core.services.case_visualization import (
    FIELD_CONFIG,
    CaseVisualizationUnavailable,
    build_case_visualization,
    graph_reference_document,
    legacy_reference_visit_origins,
    source_metadata,
)
from apps.core.throttling import CaseVisualizationSubmissionThrottle
from config.access_audit import persist_sensitive_access, sensitive_access_unavailable_response


class CaseVisualizationRequestSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=(("reference", "参考医案"), ("mine", "个人医案")))
    category = serializers.ChoiceField(choices=("", *CaseCorpusDocument.Category.values), required=False, default="")
    analysis = serializers.ChoiceField(choices=("frequency", "medication", "association", "clustering", "patterns", "relations"))
    visit_scope = serializers.ChoiceField(choices=("all", "first"), default="all")
    field = serializers.ChoiceField(choices=tuple(FIELD_CONFIG), required=False, default="syndrome")
    top_n = serializers.IntegerField(required=False, default=15, min_value=5, max_value=50)
    min_support_percent = serializers.FloatField(required=False, default=5, min_value=0.1, max_value=100)
    min_confidence_percent = serializers.FloatField(required=False, default=50, min_value=1, max_value=100)
    min_lift = serializers.FloatField(required=False, default=1.0, min_value=0, max_value=1000)
    cluster_count = serializers.IntegerField(required=False, default=3, min_value=2, max_value=8)


class CaseVisualizationMetadataQuerySerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=("reference", "mine"), default="reference")
    category = serializers.ChoiceField(choices=("", *CaseCorpusDocument.Category.values), default="")


class CaseGraphPageQuerySerializer(serializers.Serializer):
    collection = serializers.ChoiceField(choices=("nodes", "edges", "clinicalEdges"))
    offset = serializers.IntegerField(min_value=0, default=0)
    limit = serializers.IntegerField(min_value=1, max_value=500, default=250)
    mode = serializers.ChoiceField(choices=("index", "visit", "entity"), default="index")
    key = serializers.CharField(required=False, allow_blank=False, max_length=160)
    query = serializers.CharField(required=False, allow_blank=True, max_length=200)
    entity_type = serializers.CharField(required=False, allow_blank=True, max_length=64)
    evidence = serializers.BooleanField(default=False)
    entities_only = serializers.BooleanField(default=False)

    def validate(self, attrs):
        if attrs["mode"] != "index" and not attrs.get("key"):
            raise serializers.ValidationError({"key": "按实体或诊次加载时必须提供 key。"})
        return attrs


ENTITY_TYPE_ORDER = {kind: rank for rank, kind in enumerate((
    "western_diagnosis", "tcm_diagnosis", "syndrome", "treatment", "prescription",
    "formula", "herb", "tongue", "pulse", "symptom",
))}


def _rank_entities(nodes, result):
    """Keep entities that appear in clinical relations, ordered like the original entity picker."""
    visits_by_entity = {}
    for edge in result.get("clinicalEdges", []):
        if not isinstance(edge, dict):
            continue
        for endpoint in (edge.get("source"), edge.get("target")):
            visits_by_entity.setdefault(endpoint, set()).add(edge.get("visitId"))
    entities = [
        node for node in nodes
        if node.get("type") not in {"case", "visit"} and node.get("id") in visits_by_entity
    ]
    return sorted(entities, key=lambda node: (
        ENTITY_TYPE_ORDER.get(node.get("type"), 99),
        -len(visits_by_entity[node.get("id")]),
        str(node.get("label", "")),
    ))


def _with_case_labels(nodes, result):
    """Name the owning case on visit nodes so a page can label visits without loading every edge."""
    visit_ids = {node.get("id") for node in nodes if node.get("type") == "visit"}
    if not visit_ids:
        return nodes
    case_labels = {
        node.get("id"): node.get("label")
        for node in result.get("nodes", [])
        if isinstance(node, dict) and node.get("type") == "case"
    }
    case_by_visit = {
        edge.get("target"): case_labels.get(edge.get("source"))
        for edge in result.get("edges", [])
        if isinstance(edge, dict) and edge.get("type") == "has_visit" and edge.get("target") in visit_ids
    }
    raw_visits = (
        node for node in result.get("nodes", [])
        if isinstance(node, dict) and node.get("id") in visit_ids
    )
    origins = legacy_reference_visit_origins(result.get("source"), raw_visits)
    return [
        {**node, "properties": {
            **(node.get("properties") or {}),
            **origins.get(node["id"], {}),
            "病例": case_by_visit[node["id"]],
        }}
        if case_by_visit.get(node.get("id")) else node
        for node in nodes
    ]


def _page_collections(params):
    collection = params["collection"]
    mode = params["mode"]
    if mode == "index":
        if collection != "nodes":
            return ()
        if params["entities_only"]:
            return ("nodes", "clinicalEdges")
        if params.get("entity_type", "") in {"", "visit"}:
            return ("nodes", "edges")
        return ("nodes",)
    if collection == "nodes":
        return ("nodes",)
    if collection == "edges":
        return ("nodes", "edges")
    return ("nodes", "edges", "clinicalEdges")


def _owned_relation_graph(user, task_id, *, collections=None):
    tasks = AnalysisTask.objects.filter(
        pk=task_id,
        task_type=AnalysisTask.TaskType.CASE_VISUALIZATION,
        status=AnalysisTask.Status.SUCCEEDED,
    )
    if not user.is_superuser:
        tasks = tasks.filter(owner=user)
    if collections is None:
        tasks = tasks.only("id", "owner_id", "result")
    else:
        tasks = tasks.only("id", "owner_id").annotate(
            graph_view=KeyTextTransform("view", "result"),
            graph_source=KeyTransform("source", "result"),
            **{f"graph_{key}": KeyTransform(key, "result") for key in collections},
        )
    task = tasks.first()
    if task is None:
        raise NotFound("该医案图谱不存在或无权访问。")
    if collections is None:
        result = task.result
    else:
        result = {"view": task.graph_view, "source": task.graph_source}
        for key in collections:
            rows = getattr(task, f"graph_{key}")
            result[key] = rows if isinstance(rows, list) else []
    if not isinstance(result, dict) or result.get("view") != "relations":
        raise NotFound("该分析任务不包含实体关系图谱。")
    return task, result


class CaseVisualizationUnavailableAPI(APIException):
    status_code = 503
    default_code = "CASE_VISUALIZATION_UNAVAILABLE"
    default_detail = "医案可视化数据暂不可用。"


class CaseVisualizationView(APIView):
    """Private, owner-scoped aggregates. R receives chart-ready aggregates only."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [*APIView.throttle_classes, CaseVisualizationSubmissionThrottle]

    @extend_schema(
        operation_id="case_visualization_metadata",
        parameters=[CaseVisualizationMetadataQuerySerializer],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        params = CaseVisualizationMetadataQuerySerializer(data={
            "source": request.query_params.get("source", "reference"),
            "category": request.query_params.get("category", ""),
        })
        params.is_valid(raise_exception=True)
        try:
            result = source_metadata(user=request.user, **params.validated_data)
            if params.validated_data["source"] == "mine":
                cases = MedicalCase.objects.filter(owner=request.user, archived_at__isnull=True).only("id", "owner_id")[:251]
                mark_sensitive_access(request, operation="case_visualization.metadata", action="view", resources=cases)
            return Response(result)
        except CaseVisualizationUnavailable as exc:
            raise CaseVisualizationUnavailableAPI(str(exc)) from exc

    @extend_schema(request=CaseVisualizationRequestSerializer, responses=AnalysisTaskSerializer)
    def post(self, request):
        serializer = CaseVisualizationRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            result = build_case_visualization(user=request.user, values=values)
        except CaseVisualizationUnavailable as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc
        now = timezone.now()
        with transaction.atomic():
            saved = AnalysisTask.objects.create(
                owner=request.user,
                created_by=request.user,
                task_type=AnalysisTask.TaskType.CASE_VISUALIZATION,
                status=AnalysisTask.Status.SUCCEEDED,
                input_parameters={
                    "analysisKind": "case_visualization",
                    "name": f"医案{ {'frequency': '频数统计', 'medication': '用药特征', 'association': '药物关联分析', 'clustering': '药物聚类', 'patterns': '证治关联', 'relations': '知识图谱'}[values['analysis']] }",
                    "analysis": values["analysis"],
                    "source": values["source"],
                    "category": values.get("category", ""),
                    "visitScope": values.get("visit_scope", "all"),
                    "field": values.get("field"),
                    "topN": values.get("top_n"),
                    "minSupportPercent": values.get("min_support_percent"),
                    "minConfidencePercent": values.get("min_confidence_percent"),
                    "minLift": values.get("min_lift"),
                    "clusterCount": values.get("cluster_count"),
                },
                progress=100,
                result=result,
                started_at=now,
                finished_at=now,
            )
            resources = [saved]
            if values["source"] == "mine":
                cases = MedicalCase.objects.filter(
                    owner=request.user, archived_at__isnull=True,
                ).only("id", "owner_id").order_by("id")[:MAX_ACCESS_REFERENCES]
                resources = chain(resources, cases)
            mark_sensitive_access(
                request,
                operation="case_visualization.create",
                action=SensitiveAccessEvent.Action.ANALYZE,
                resources=resources,
            )
            try:
                persist_sensitive_access(request, status_code=status.HTTP_201_CREATED)
            except DatabaseError:
                transaction.set_rollback(True)
                return sensitive_access_unavailable_response(request)
            data = AnalysisTaskSerializer(saved).data
        return Response(data, status=status.HTTP_201_CREATED)


class CaseVisualizationReferenceView(APIView):
    """Resolve only a visit from a graph the requesting user may read."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [*APIView.throttle_classes, ScopedRateThrottle]
    throttle_scope = "case_graph_page"

    @extend_schema(operation_id="case_visualization_graph_reference", responses=OpenApiTypes.OBJECT)
    def get(self, request, task_id, visit_id):
        task, graph = _owned_relation_graph(request.user, task_id, collections=("nodes",))
        visit = next((node for node in graph["nodes"] if isinstance(node, dict)
                      and node.get("type") == "visit" and node.get("id") == visit_id), None)
        if not visit:
            raise NotFound("该诊次不在所选图谱中。")
        document = graph_reference_document(graph.get("source"), visit)
        if document is None:
            raise NotFound("无法核验图谱生成时的医案版本或原始记录，未加载其他版本。")
        mark_sensitive_access(
            request, operation="case_visualization.graph_reference",
            action=SensitiveAccessEvent.Action.VIEW, resources=[task],
        )
        return Response({
            **serialize_document(document, detail=True),
            "isActiveRelease": document.release.is_active,
        })


class CaseVisualizationGraphPageView(APIView):
    """Read a page of the graph belonging to an authorized task."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [*APIView.throttle_classes, ScopedRateThrottle]
    throttle_scope = "case_graph_page"

    @extend_schema(
        operation_id="case_visualization_graph_page",
        parameters=[CaseGraphPageQuerySerializer],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request, task_id):
        params = CaseGraphPageQuerySerializer(data=request.query_params)
        is_valid = params.is_valid()
        collections = _page_collections(params.validated_data) if is_valid else ()
        task, result = _owned_relation_graph(request.user, task_id, collections=collections)
        if not is_valid:
            raise serializers.ValidationError(params.errors)
        mark_sensitive_access(
            request,
            operation="case_visualization.graph_page",
            action=SensitiveAccessEvent.Action.VIEW,
            resources=[task],
        )

        collection = params.validated_data["collection"]
        offset = params.validated_data["offset"]
        limit = params.validated_data["limit"]
        mode = params.validated_data["mode"]
        key = params.validated_data.get("key")
        query = params.validated_data.get("query", "").strip()
        entity_type = params.validated_data.get("entity_type", "")
        include_evidence = params.validated_data["evidence"]
        entities_only = params.validated_data["entities_only"]
        rows = result.get(collection, [])
        if not isinstance(rows, list):
            rows = []
        if mode == "index":
            filtered_rows = [
                node for node in rows
                if isinstance(node, dict)
                and (not entity_type or node.get("type") == entity_type)
                and (not query or query.casefold() in str(node.get("label", "")).casefold())
            ] if collection == "nodes" else []
            if entities_only:
                filtered_rows = _rank_entities(filtered_rows, result)
            page = filtered_rows[offset:offset + limit]
            node_page = page if include_evidence else [
                {key: value for key, value in node.items() if key != "evidence"}
                for node in page
            ]
            page = node_page
            count = len(filtered_rows)
            has_more = offset + len(page) < count
        else:
            node_rows = result.get("nodes", [])
            node_map = {
                node.get("id"): node for node in node_rows
                if isinstance(node, dict) and isinstance(node.get("id"), str)
            }
            if collection == "nodes":
                page = node_rows[offset:offset + limit]
                if not include_evidence:
                    page = [
                        {field: value for field, value in node.items() if field != "evidence"}
                        for node in page
                    ]
                return Response({
                    "taskId": task.pk,
                    "collection": collection,
                    "mode": mode,
                    "key": key,
                    "offset": offset,
                    "limit": limit,
                    "count": len(node_rows),
                    "hasMore": offset + len(page) < len(node_rows),
                    "results": page,
                    "nodes": page,
                })
            if mode == "visit":
                edge_key = "visitId" if collection == "clinicalEdges" else None
                scoped_rows = [
                    edge for edge in rows
                    if isinstance(edge, dict) and (
                        edge.get(edge_key) == key if edge_key
                        else edge.get("source") == key or edge.get("target") == key
                    )
                ]
            else:
                if key not in node_map:
                    raise serializers.ValidationError({"key": "所选实体不存在。"})
                scoped_rows = [
                    edge for edge in rows
                    if isinstance(edge, dict)
                    and (edge.get("source") == key or edge.get("target") == key)
                ]
            page = scoped_rows[offset:offset + limit]
            selected_ids = {key}
            selected_ids.update(
                endpoint
                for edge in page
                for endpoint in (edge.get("source"), edge.get("target"))
                if isinstance(endpoint, str)
            )
            node_page = [
                node_map[node_id]
                for node_id in selected_ids
                if node_id in node_map
                and (mode != "entity" or node_id == key or node_map[node_id].get("type") not in {"case", "visit"})
            ]
            if not include_evidence:
                node_page = [
                    {field: value for field, value in node.items() if field != "evidence"}
                    for node in node_page
                ]
            if not include_evidence:
                page = [
                    {field: value for field, value in edge.items() if field != "evidence"}
                    for edge in page
                ]
            count = len(scoped_rows)
            has_more = offset + len(page) < count
        node_page = _with_case_labels(node_page, result)
        if collection == "nodes":
            page = node_page
        return Response({
            "taskId": task.pk,
            "collection": collection,
            "mode": mode,
            "key": key,
            "offset": offset,
            "limit": limit,
            "count": count,
            "hasMore": has_more,
            "results": page,
            "nodes": node_page,
        })


def _stream_graph_json(result):
    chunks = []
    size = 0
    for fragment in JSONEncoder(ensure_ascii=False, default=str).iterencode(result):
        chunks.append(fragment)
        size += len(fragment)
        if size >= 32 * 1024:
            yield "".join(chunks)
            chunks.clear()
            size = 0
    if chunks:
        yield "".join(chunks)


class CaseVisualizationExportView(APIView):
    """Stream full graph JSON for download; only called on explicit user request."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [*APIView.throttle_classes, ScopedRateThrottle]
    throttle_scope = "case_graph_export"

    @extend_schema(
        operation_id="case_visualization_graph_export",
        responses={(200, "application/json"): OpenApiTypes.OBJECT},
    )
    def get(self, request, task_id):
        task, result = _owned_relation_graph(request.user, task_id)
        mark_sensitive_access(
            request,
            operation="case_visualization.export",
            action="download",
            resources=[task],
        )
        filename = f"case-graph-{task.pk}.json"
        response = StreamingHttpResponse(
            _stream_graph_json(result),
            content_type="application/json; charset=utf-8",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
