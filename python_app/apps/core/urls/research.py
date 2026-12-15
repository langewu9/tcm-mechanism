from django.urls import include, path
from rest_framework.routers import DefaultRouter

from ..views import AnalysisTaskViewSet, MedicalCaseViewSet, ResearchAssistantView, ResearchDatasetViewSet, ResearchDashboardView
from ..views.case_visualization import (
    CaseVisualizationExportView,
    CaseVisualizationGraphPageView,
    CaseVisualizationReferenceView,
    CaseVisualizationView,
)
from ..views.docking import DockingView, DockingPoseView, DockingReceptorView
from ..views.target_prediction import (
    DTICompoundSearchView,
    DTIPredictionMetadataView,
    DTIPredictionView,
    DTITargetSearchView,
)
from ..views.research import ResearchAssistantCasesView, VisualizationArtifactDownloadView
from ..views.text_analysis import TextAnalysisView

router = DefaultRouter()
router.register("datasets", ResearchDatasetViewSet, basename="dataset")
router.register("cases", MedicalCaseViewSet, basename="case")
router.register("analysis-tasks", AnalysisTaskViewSet, basename="analysis-task")

urlpatterns = [
    path("docking/", DockingView.as_view()),
    path("docking/<int:pk>/receptor/", DockingReceptorView.as_view()),
    path("docking/<int:pk>/poses/<int:index>/", DockingPoseView.as_view()),
    path("target-prediction/compounds/", DTICompoundSearchView.as_view()),
    path("target-prediction/targets/", DTITargetSearchView.as_view()),
    path("target-prediction/metadata/", DTIPredictionMetadataView.as_view()),
    path("target-prediction/", DTIPredictionView.as_view()),
    path("case-corpus/", include("apps.case_rag.urls")),
    path("dashboard/", ResearchDashboardView.as_view(), name="research-dashboard"),
    path("assistant/", ResearchAssistantView.as_view(), name="research-assistant"),
    path("assistant/<int:task_id>/cases/", ResearchAssistantCasesView.as_view(), name="research-assistant-cases"),
    path("text-analysis/", TextAnalysisView.as_view(), name="text-analysis"),
    path("case-visualizations/", CaseVisualizationView.as_view(), name="case-visualizations"),
    path("case-visualizations/<int:task_id>/graph/", CaseVisualizationGraphPageView.as_view(), name="case-visualization-graph"),
    path("case-visualizations/<int:task_id>/graph/reference/<str:visit_id>/",
         CaseVisualizationReferenceView.as_view(), name="case-visualization-graph-reference"),
    path("case-visualizations/<int:task_id>/graph/export/", CaseVisualizationExportView.as_view(), name="case-visualization-export"),
    path("", include(router.urls)),
    path(
        "analysis-artifacts/<int:pk>/download/",
        VisualizationArtifactDownloadView.as_view(),
        name="analysis-artifact-download",
    ),
]
