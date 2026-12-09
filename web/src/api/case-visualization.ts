import { apiRequest } from "./client";
import type { AnalysisTask, AnalysisTaskSummaryPage } from "./datasets";

export type CaseVisualizationSource = "reference" | "mine";
export type CaseVisualizationField = {
  key: string;
  label: string;
  validRecordCount: number;
  missingRecordCount: number;
};
export type CaseVisualizationMetadata = {
  source: { key: CaseVisualizationSource; label: string; version: string | null; checksumSha256: string | null; category: string | null };
  recordCount: number;
  firstVisitCount?: number;
  fields: CaseVisualizationField[];
  categories: Array<{ key: string; label: string; count: number }>;
};
export type CaseGraphEvidence = { sheet: string; row: number; field: string; value?: string };
export type CaseGraphNode = {
  id: string;
  type: string;
  typeLabel: string;
  label: string;
  properties: Record<string, string | number>;
  evidence: CaseGraphEvidence[];
};
export type CaseGraphEdge = {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
  properties: Record<string, string | number>;
  evidence: CaseGraphEvidence[];
};
export type ClinicalGraphEdge = CaseGraphEdge & { visitId: string; explicit: boolean };
export type CaseKnowledgeGraph = {
  schemaVersion: string;
  scope: string;
  scopeLabel: string;
  sourceSheet: string;
  sourceSheets: string[];
  sourceVisitCount: number;
  includedVisitCount: number;
  omittedVisitCount: number;
  caseCount: number;
  entityCount: number;
  relationshipCount: number;
  limits: { maxVisits: number; maxEntities: number; maxRelationships: number };
  nodes: CaseGraphNode[];
  edges: CaseGraphEdge[];
  clinicalEdges?: ClinicalGraphEdge[];
};
export type CaseVisualizationRequest = {
  source: CaseVisualizationSource;
  category?: string;
  analysis: "frequency" | "medication" | "association" | "clustering" | "patterns" | "relations";
  visit_scope?: "all" | "first";
  field?: string;
  top_n?: number;
  min_support_percent?: number;
  min_confidence_percent?: number;
  min_lift?: number;
  cluster_count?: number;
};

export const getCaseVisualizationMetadata = (source: CaseVisualizationSource, category = "") =>
  apiRequest<CaseVisualizationMetadata>(`/api/v1/research/case-visualizations/?source=${source}${category ? `&category=${encodeURIComponent(category)}` : ""}`);
export const createCaseVisualization = (input: CaseVisualizationRequest) =>
  apiRequest<AnalysisTask>("/api/v1/research/case-visualizations/", { method: "POST", body: input });
export const getCaseVisualizationHistory = () =>
  apiRequest<AnalysisTaskSummaryPage>("/api/v1/research/analysis-tasks/summaries/?page=1&task_type=case_visualization");
