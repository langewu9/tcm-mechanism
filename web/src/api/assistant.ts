import { apiRequest } from "./client";
import type { AnalysisTask } from "./datasets";
import type { ReferenceCase } from "./caseCorpus";

export type SymptomPolarity = "present" | "absent";

export type ResearchAssistantRequest = {
  question: string;
  entityIds: number[];
  useModel: boolean;
  rewriteQuery?: boolean;
  useVector?: boolean;
  confirmModelSharing: boolean;
  caseIds?: number[];
  caseCategory?: string;
  confirmationTaskId?: number;
  confirmationChoice?: SymptomPolarity;
};

export const createResearchAssistantTask = (data: ResearchAssistantRequest) =>
  apiRequest<AnalysisTask>("/api/v1/research/assistant/", { method: "POST", body: data });

export const getAssistantCasePage = (taskId: number, page: number, signal?: AbortSignal) =>
  apiRequest<{ page: number; pageSize: number; count: number; results: ReferenceCase[] }>(
    `/api/v1/research/assistant/${taskId}/cases/?page=${page}`, { signal, cache: "no-store" },
  );
