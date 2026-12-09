from itertools import chain

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.case_rag.models import CaseCorpusDocument
from apps.core.models import AnalysisTask, MedicalCase
from apps.core.serializers import AnalysisTaskSerializer
from apps.core.services.access_audit import mark_sensitive_access
from apps.core.services.case_visualization import (
    FIELD_CONFIG,
    CaseVisualizationUnavailable,
    build_case_visualization,
    source_metadata,
)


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


class CaseVisualizationUnavailableAPI(APIException):
    status_code = 503
    default_code = "CASE_VISUALIZATION_UNAVAILABLE"
    default_detail = "医案可视化数据暂不可用。"


class CaseVisualizationView(APIView):
    """Private, owner-scoped aggregates. R receives chart-ready aggregates only."""

    permission_classes = [IsAuthenticated]

    @extend_schema(operation_id="case_visualization_metadata", responses=OpenApiTypes.OBJECT)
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
            resources = chain(resources, MedicalCase.objects.filter(
                owner=request.user, archived_at__isnull=True,
            ).only("id", "owner_id")[:250])
        mark_sensitive_access(request, operation="case_visualization.create", action="analyze", resources=resources)
        return Response(AnalysisTaskSerializer(saved).data, status=status.HTTP_201_CREATED)
