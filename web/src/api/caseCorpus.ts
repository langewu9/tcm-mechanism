import { apiRequest } from "./client";

export type CaseCategory = "" | "pulmonary" | "fibrosis_test" | "stroke" | "stomach" | "pharyngitis" | "general";
export type CaseCorpusSummary = {
  available: boolean; sourceName: string; version: string | null; checksumSha256: string | null;
  recordCount: number; retrievalMethod: "keyword";
  categories: Array<{ key: CaseCategory; label: string; count: number }>;
  queryRewriteAvailable?: boolean;
  vectorRetrievalAvailable?: boolean;
  modelConfiguration?: { configured: boolean; name: string | null; version: string | null };
};
export type ReferenceCase = {
  id: number; refId: string; caseId: string; category: CaseCategory; categoryLabel: string; title: string;
  clinicalFeatures: Record<string, string>; source: string; sourceLink: string; sourceDoctor: string;
  sourceSheet: string; sourceVersion: string; recordStatus: string; originalExcerpt: string;
  vectorOnly?: boolean;
  matchEvidence?: { term: string; quote: string; polarity?: "present" | "absent" }[];
  originalText?: string; structuredData?: Record<string, string | null>; workbookName?: string; visitStage?: string;
  contentSha256?: string; sourceChecksumSha256?: string; selected?: boolean;
};
export type CaseCorpusPage = { summary: CaseCorpusSummary; count: number; page: number; pageSize: number; results: ReferenceCase[] };
export const getCaseCorpusSummary = () => apiRequest<CaseCorpusSummary>("/api/v1/research/case-corpus/summary/");
export const getCaseCorpus = (q = "", category: CaseCategory = "", page = 1) =>
  apiRequest<CaseCorpusPage>(`/api/v1/research/case-corpus/?${new URLSearchParams({ q, category, page: String(page) })}`);
export const getReferenceCase = (id: number) => apiRequest<ReferenceCase>(`/api/v1/research/case-corpus/${id}/`);
export type GraphReferenceCase = ReferenceCase & { isActiveRelease: boolean };
export const getGraphReferenceCase = (taskId: number, visitId: string) =>
  apiRequest<GraphReferenceCase>(`/api/v1/research/case-visualizations/${taskId}/graph/reference/${encodeURIComponent(visitId)}/`);
