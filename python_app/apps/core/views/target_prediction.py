from rest_framework import serializers, status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema

from apps.core.exceptions import TaskQueueUnavailable
from apps.core.models import AnalysisTask
from apps.core.serializers import AnalysisTaskSerializer
from apps.core.services.dti_prediction import (
    DTIPredictorUnavailable,
    get_prediction_metadata,
    search_compounds,
    search_targets,
)


class PredictorUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "靶点预测模型服务暂不可用。"
    default_code = "dti_predictor_unavailable"


def _search(searcher, request):
    query = request.query_params.get("q", "").strip()
    if len(query) > 160:
        raise ValidationError("搜索词不能超过 160 个字符。")
    try:
        return Response(searcher(query))
    except DTIPredictorUnavailable as exc:
        raise PredictorUnavailable(str(exc)) from exc


class DTICompoundSearchView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OpenApiParameter("q", OpenApiTypes.STR, required=False)], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return _search(search_compounds, request)


class DTITargetSearchView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(parameters=[OpenApiParameter("q", OpenApiTypes.STR, required=False)], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return _search(search_targets, request)


class DTIPredictionMetadataView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        try:
            return Response(get_prediction_metadata())
        except DTIPredictorUnavailable as exc:
            raise PredictorUnavailable(str(exc)) from exc


class DTIPredictionRequestSerializer(serializers.Serializer):
    compoundIds = serializers.ListField(
        child=serializers.CharField(max_length=160, allow_blank=False), min_length=1, max_length=3
    )
    targetAccessions = serializers.ListField(
        child=serializers.CharField(max_length=32, allow_blank=False), max_length=500, required=False, default=list
    )
    topN = serializers.IntegerField(min_value=1, max_value=200, required=False, default=100)

    def validate_compoundIds(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("化合物不能重复选择。")
        return value

    def validate_targetAccessions(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("靶点不能重复选择。")
        return value


class DTIPredictionView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=DTIPredictionRequestSerializer, responses={202: AnalysisTaskSerializer})
    def post(self, request):
        serializer = DTIPredictionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        parameters = serializer.validated_data
        if parameters["targetAccessions"]:
            target_count = len(parameters["targetAccessions"])
        else:
            try:
                target_count = int(get_prediction_metadata()["targetCount"])
            except (DTIPredictorUnavailable, KeyError, TypeError, ValueError) as exc:
                raise PredictorUnavailable("无法读取 DeepDTA 支持的靶点范围，请确认模型服务正常。") from exc
        if len(parameters["compoundIds"]) * target_count > 20000:
            raise ValidationError("单次最多预测 20,000 组化合物—靶点组合，请缩小选择范围。")
        task = AnalysisTask.objects.create(
            owner=request.user,
            created_by=request.user,
            task_type=AnalysisTask.TaskType.TARGET_PREDICTION,
            input_parameters={
                "analysisKind": "target_prediction",
                "algorithm": "DeepDTA（KIBA）",
                "compoundIds": parameters["compoundIds"],
                "targetAccessions": parameters["targetAccessions"],
                "targetScope": "selected" if parameters["targetAccessions"] else "kiba_exact_sequence_panel",
                "targetCount": target_count,
                "topN": parameters["topN"],
            },
            result={},
        )
        try:
            from apps.core.tasks import run_dti_target_prediction_task

            run_dti_target_prediction_task.apply_async(args=[task.pk])
        except Exception as exc:
            from django.utils import timezone

            task.status = AnalysisTask.Status.FAILED
            task.progress = 100
            task.error_summary = "预测任务未能进入队列，请稍后重试。"
            task.finished_at = timezone.now()
            task.save(update_fields=["status", "progress", "error_summary", "finished_at"])
            raise TaskQueueUnavailable() from exc
        return Response(AnalysisTaskSerializer(task).data, status=status.HTTP_202_ACCEPTED)
