import { apiRequest, apiRequestBlob } from "./client";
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
export type CaseGraphEvidence = {
  sheet?: string;
  row?: number;
  field: string;
  value?: string;
  sourceRecordId?: string;
  literature?: { id: string; title: string; url: string; page: string; section: string };
};
export type SyndromeTreatmentReview = {
  syndrome: string;
  treatment: string;
  status: "pending" | "priority_review";
  mappingIds: string[];
  reason?: string;
  evidence?: CaseGraphEvidence;
};
export type ResearchDisease = {
  code: string;
  label: string;
  included: boolean;
  group?: string;
  reason?: string;
  basis?: string;
  ppfRecorded?: boolean;
};
export type CaseGraphNode = {
  id: string;
  type: string;
  typeLabel: string;
  label: string;
  properties: Record<string, string | number>;
  evidence: CaseGraphEvidence[];
  syndromeTreatmentReview?: SyndromeTreatmentReview[];
  researchDisease?: ResearchDisease;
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
  taskId?: number;
  source?: CaseVisualizationMetadata["source"];
  schemaVersion: string;
  mappingVersion?: string;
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

export type CaseGraphCollection = "nodes" | "edges" | "clinicalEdges";
export type CaseGraphPage<T> = {
  taskId: number;
  collection: CaseGraphCollection;
  mode: "index" | "visit" | "entity";
  key?: string;
  offset: number;
  limit: number;
  count: number;
  hasMore: boolean;
  results: T[];
  nodes: CaseGraphNode[];
};

export const getCaseVisualizationMetadata = (source: CaseVisualizationSource, category = "") =>
  apiRequest<CaseVisualizationMetadata>(`/api/v1/research/case-visualizations/?source=${source}${category ? `&category=${encodeURIComponent(category)}` : ""}`);
export const createCaseVisualization = (input: CaseVisualizationRequest) =>
  apiRequest<AnalysisTask>("/api/v1/research/case-visualizations/", { method: "POST", body: input });
export type CaseGraphPageOptions = {
  offset?: number;
  limit?: number;
  mode?: "index" | "visit" | "entity";
  key?: string;
  query?: string;
  entityType?: string;
  entitiesOnly?: boolean;
  evidence?: boolean;
};
export const getCaseGraphPage = <T>(taskId: number, collection: CaseGraphCollection, options: CaseGraphPageOptions = {}) => {
  const { offset = 0, limit = 500, mode = "index", key, query, entityType, entitiesOnly = false, evidence = false } = options;
  const search = new URLSearchParams({ collection, offset: String(offset), limit: String(limit), mode });
  if (key) search.set("key", key);
  if (query) search.set("query", query);
  if (entityType) search.set("entity_type", entityType);
  if (entitiesOnly) search.set("entities_only", "true");
  if (evidence) search.set("evidence", "true");
  return apiRequest<CaseGraphPage<T>>(
    `/api/v1/research/case-visualizations/${taskId}/graph/?${search.toString()}`,
  );
};
/** Reads every page of one collection. Callers keep the scope small: one visit, one entity or the visit index. */
export async function getAllCaseGraphPages<T>(
  taskId: number,
  collection: CaseGraphCollection,
  options: Omit<CaseGraphPageOptions, "offset" | "limit"> = {},
) {
  const results: T[] = [];
  const nodes = new Map<string, CaseGraphNode>();
  let offset = 0;
  while (true) {
    const page = await getCaseGraphPage<T>(taskId, collection, { ...options, offset, limit: 500 });
    if (page.taskId !== taskId || page.collection !== collection || page.offset !== offset
      || page.mode !== (options.mode ?? "index") || (page.key ?? "") !== (options.key ?? "")) {
      throw new Error("图谱分页与所选范围不一致。");
    }
    results.push(...page.results);
    page.nodes.forEach(node => nodes.set(node.id, node));
    offset += page.results.length;
    if (!page.hasMore || page.results.length === 0) break;
  }
  return { results, nodes: [...nodes.values()] };
}
export const getCaseVisualizationHistory = () =>
  apiRequest<AnalysisTaskSummaryPage>("/api/v1/research/analysis-tasks/summaries/?page=1&task_type=case_visualization");

export const exportCaseGraph = (taskId: number) =>
  apiRequestBlob(`/api/v1/research/case-visualizations/${taskId}/graph/export/`);
