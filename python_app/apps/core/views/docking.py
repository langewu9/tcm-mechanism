import math
from pathlib import Path
from uuid import uuid4

from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import TaskQueueUnavailable
from apps.core.models import AnalysisTask
from apps.core.services.docking import dock_batch


class DockingRequestSerializer(serializers.Serializer):
    receptor = serializers.FileField()
    ligands = serializers.ListField(child=serializers.FileField(), min_length=1, max_length=30)
    cleanReceptor = serializers.BooleanField(required=False, default=True)
    center_x = serializers.FloatField()
    center_y = serializers.FloatField()
    center_z = serializers.FloatField()
    size_x = serializers.FloatField(min_value=1, max_value=40)
    size_y = serializers.FloatField(min_value=1, max_value=40)
    size_z = serializers.FloatField(min_value=1, max_value=40)


class DockingTaskCreatedSerializer(serializers.Serializer):
    id = serializers.IntegerField()


class DockingView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]

    @extend_schema(request=DockingRequestSerializer, responses={202: DockingTaskCreatedSerializer})
    def post(self, request):
        receptors = request.FILES.getlist("receptor")
        ligands = request.FILES.getlist("ligands")
        if len(receptors) != 1 or not 1 <= len(ligands) <= 30:
            raise ValidationError("请上传一个受体和 1–30 个配体。")
        clean_receptor_value = str(request.data.get("cleanReceptor", "true")).strip().lower()
        if clean_receptor_value not in {"true", "false", "1", "0", "yes", "no"}:
            raise ValidationError("受体自动清理选项无效。")
        clean_receptor = clean_receptor_value in {"true", "1", "yes"}
        uploads = [*receptors, *ligands]
        for i, upload in enumerate(uploads):
            extensions = {".pdb", ".pdbqt"} if i == 0 else {".pdb", ".sdf", ".pdbqt"}
            if Path(upload.name).suffix.lower() not in extensions or not 0 < upload.size <= (16 if i == 0 else 2) * 1024**2:
                raise ValidationError(f"{upload.name} 的格式或大小超出限制。")
        box = {}
        for prefix, low, high in [("center", -10000, 10000), ("size", 1, 40)]:
            for axis in "xyz":
                name = f"{prefix}_{axis}"
                try:
                    value = float(request.data[name])
                except (KeyError, TypeError, ValueError):
                    raise ValidationError(f"请填写搜索盒参数 {name}。")
                if not math.isfinite(value) or not low <= value <= high:
                    raise ValidationError(f"{name} 须在 {low} 至 {high} Å 之间。")
                box[name] = value
        directory = f"docking/{request.user.pk}/{uuid4().hex}"
        keys = []
        try:
            for i, upload in enumerate(uploads):
                keys.append(default_storage.save(f"{directory}/input-{i}{Path(upload.name).suffix.lower()}", upload))
            job = AnalysisTask.objects.create(owner=request.user, created_by=request.user, task_type="docking",
                input_parameters={"analysisKind": "docking", "name": "Vina · " + receptors[0].name,
                                  "box": box, "receptorName": receptors[0].name, "directory": directory,
                                  "receptor": keys[0], "files": keys[1:], "cleanReceptor": clean_receptor},
                result={"ligands": [{"name": f.name, "status": "queued"} for f in ligands]})
        except Exception:
            for key in keys:
                default_storage.delete(key)
            raise
        try:
            dock_batch.delay(job.pk)
        except Exception as exc:
            AnalysisTask.objects.filter(pk=job.pk, status="queued").update(status="failed", finished_at=timezone.now(),
                                                                         error_summary="对接任务未能进入队列。")
            raise TaskQueueUnavailable() from exc
        return Response({"id": job.pk}, status=202)


class DockingReceptorView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request, pk):
        task = get_object_or_404(AnalysisTask, pk=pk, owner=request.user, task_type="docking")
        key = task.result.get("preparedReceptor") or task.input_parameters.get("receptor")
        if not key or not default_storage.exists(key):
            raise Http404
        return FileResponse(default_storage.open(key, "rb"), as_attachment=True,
                            filename="prepared-receptor.pdbqt" if task.result.get("preparedReceptor")
                            else task.input_parameters["receptorName"])


class DockingPoseView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request, pk, index):
        task = get_object_or_404(AnalysisTask, pk=pk, owner=request.user, task_type="docking")
        rows = task.result.get("ligands", [])
        if index >= len(rows) or not rows[index].get("pose"):
            raise Http404
        return FileResponse(default_storage.open(rows[index]["pose"], "rb"), as_attachment=True,
                            filename=f"{index + 1}-{Path(rows[index]['name']).stem}-vina.pdbqt")
