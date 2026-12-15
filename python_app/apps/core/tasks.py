import logging

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from config.runtime_logs import record_runtime_event

from apps.core.models import AnalysisTask
from apps.core.services.external_analysis import execute_external_analysis
from apps.core.services.case_analysis import CaseAnalysisError, CaseModelUnavailable, run_case_analysis
from apps.core.services.docking import dock_batch  # noqa: F401 - register Celery task
from apps.core.services.home_stats import refresh_home_stats
from apps.core.services.research_assistant import ResearchAssistantError, run_research_assistant
from apps.core.services.visualization import VisualizationInputError, execute_visualization_task
from apps.core.services.dti_prediction import (
    DTIPredictionInputError,
    DTIPredictorUnavailable,
    run_dti_prediction,
)


logger = logging.getLogger(__name__)


@shared_task(name="core.refresh_home_stats")
def refresh_home_stats_task():
    refresh_home_stats()


@shared_task(name="core.analyze_medical_case")
def run_case_analysis_task(task_id: int) -> dict[str, str | int]:
    claimed = AnalysisTask.objects.filter(
        pk=task_id,
        task_type=AnalysisTask.TaskType.CASE_LINK,
        status=AnalysisTask.Status.QUEUED,
    ).update(status=AnalysisTask.Status.RUNNING, progress=5, started_at=timezone.now())
    if not claimed:
        return {"status": "skipped", "taskId": task_id}
    try:
        task = AnalysisTask.objects.select_related("medical_case").get(pk=task_id)
        result = run_case_analysis(task)
        AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
            result=result,
            status=AnalysisTask.Status.SUCCEEDED,
            progress=100,
            finished_at=timezone.now(),
        )
        return {"status": AnalysisTask.Status.SUCCEEDED, "taskId": task_id}
    except (CaseAnalysisError, CaseModelUnavailable) as exc:
        record_runtime_event("case.rejected", task_id=task_id, exception=exc)
        public_message = str(exc)
        logger.info("Medical case analysis rejected task_id=%s error_type=%s", task_id, type(exc).__name__)
    except Exception as exc:
        record_runtime_event("case.failed", task_id=task_id, exception=exc)
        public_message = "医案分析失败，请稍后重试或联系平台管理员并提供任务编号。"
        logger.error("Medical case analysis failed task_id=%s error_type=%s", task_id, type(exc).__name__)
    AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
        status=AnalysisTask.Status.FAILED,
        progress=100,
        error_summary=public_message,
        finished_at=timezone.now(),
    )
    return {"status": AnalysisTask.Status.FAILED, "taskId": task_id}


@shared_task(name="core.research_assistant")
def run_research_assistant_task(task_id: int) -> dict[str, str | int]:
    claimed = AnalysisTask.objects.filter(
        pk=task_id,
        task_type=AnalysisTask.TaskType.RESEARCH_ASSISTANT,
        status=AnalysisTask.Status.QUEUED,
    ).update(status=AnalysisTask.Status.RUNNING, progress=5, started_at=timezone.now())
    if not claimed:
        return {"status": "skipped", "taskId": task_id}
    try:
        task = AnalysisTask.objects.get(pk=task_id)
        result = run_research_assistant(task)
        AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
            result=result,
            status=AnalysisTask.Status.SUCCEEDED,
            progress=100,
            finished_at=timezone.now(),
        )
        return {"status": AnalysisTask.Status.SUCCEEDED, "taskId": task_id}
    except (ResearchAssistantError, CaseModelUnavailable) as exc:
        record_runtime_event("assistant.rejected", task_id=task_id, exception=exc)
        public_message = str(exc)
        logger.info("Research assistant task rejected task_id=%s error_type=%s", task_id, type(exc).__name__)
    except Exception as exc:
        record_runtime_event("assistant.failed", task_id=task_id, exception=exc)
        public_message = "科研助手分析失败，请稍后重试或联系平台管理员并提供任务编号。"
        logger.error("Research assistant task failed task_id=%s error_type=%s", task_id, type(exc).__name__)
    AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
        status=AnalysisTask.Status.FAILED,
        progress=100,
        error_summary=public_message,
        finished_at=timezone.now(),
    )
    return {"status": AnalysisTask.Status.FAILED, "taskId": task_id}


@shared_task(name="core.external_analysis")
def run_external_analysis_task(task_id: int) -> dict[str, str | int]:
    claimed = AnalysisTask.objects.filter(
        pk=task_id,
        status=AnalysisTask.Status.QUEUED,
    ).update(status=AnalysisTask.Status.RUNNING, progress=5, started_at=timezone.now())
    if not claimed:
        return {"status": "skipped", "taskId": task_id}
    try:
        task = AnalysisTask.objects.get(pk=task_id)
        return execute_external_analysis(task)
    except Exception as exc:
        record_runtime_event("external.failed", task_id=task_id, exception=exc)
        logger.exception("External analysis worker failed task_id=%s", task_id)
        with transaction.atomic():
            AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
                status=AnalysisTask.Status.FAILED,
                progress=100,
                error_summary="外部分析失败，请联系管理员并提供任务编号。",
                finished_at=timezone.now(),
            )
        return {"status": AnalysisTask.Status.FAILED, "taskId": task_id}


@shared_task(name="core.render_visualization")
def run_visualization_task(task_id: int) -> dict[str, str | int]:
    claimed = AnalysisTask.objects.filter(
        pk=task_id,
        task_type=AnalysisTask.TaskType.VISUALIZATION,
        status=AnalysisTask.Status.QUEUED,
    ).update(status=AnalysisTask.Status.RUNNING, progress=5, started_at=timezone.now())
    if not claimed:
        return {"status": "skipped", "taskId": task_id}
    try:
        task = AnalysisTask.objects.get(pk=task_id)
        result = execute_visualization_task(task)
        AnalysisTask.objects.filter(pk=task_id).update(
            result=result,
            status=AnalysisTask.Status.SUCCEEDED,
            progress=100,
            finished_at=timezone.now(),
        )
        return {"status": AnalysisTask.Status.SUCCEEDED, "taskId": task_id}
    except VisualizationInputError as exc:
        record_runtime_event("visualization.rejected", task_id=task_id, exception=exc)
        public_message = str(exc)
        logger.info("Visualization input rejected task_id=%s", task_id)
    except Exception as exc:
        record_runtime_event("visualization.failed", task_id=task_id, exception=exc)
        logger.exception("R visualization worker failed task_id=%s", task_id)
        public_message = "R 图表生成失败，请稍后重试或联系平台管理员并提供任务编号。"
    AnalysisTask.objects.filter(pk=task_id).update(
        status=AnalysisTask.Status.FAILED,
        progress=100,
        error_summary=public_message,
        finished_at=timezone.now(),
    )
    return {"status": AnalysisTask.Status.FAILED, "taskId": task_id}


@shared_task(name="core.predict_dti_targets")
def run_dti_target_prediction_task(task_id: int) -> dict[str, str | int]:
    claimed = AnalysisTask.objects.filter(
        pk=task_id,
        task_type=AnalysisTask.TaskType.TARGET_PREDICTION,
        status=AnalysisTask.Status.QUEUED,
    ).update(status=AnalysisTask.Status.RUNNING, progress=5, started_at=timezone.now())
    if not claimed:
        return {"status": "skipped", "taskId": task_id}
    try:
        task = AnalysisTask.objects.get(pk=task_id)
        AnalysisTask.objects.filter(pk=task_id).update(progress=15)
        result = run_dti_prediction(task.input_parameters)
        AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
            result=result,
            status=AnalysisTask.Status.SUCCEEDED,
            progress=100,
            finished_at=timezone.now(),
        )
        return {"status": AnalysisTask.Status.SUCCEEDED, "taskId": task_id}
    except DTIPredictionInputError as exc:
        public_message = str(exc)
    except DTIPredictorUnavailable as exc:
        public_message = str(exc)
    except Exception as exc:
        record_runtime_event("dti_prediction.failed", task_id=task_id, exception=exc)
        logger.exception("DTI target prediction worker failed task_id=%s", task_id)
        public_message = "靶点预测失败，请稍后重试并提供任务编号。"
    AnalysisTask.objects.filter(pk=task_id, status=AnalysisTask.Status.RUNNING).update(
        status=AnalysisTask.Status.FAILED,
        progress=100,
        error_summary=public_message,
        finished_at=timezone.now(),
    )
    return {"status": AnalysisTask.Status.FAILED, "taskId": task_id}
