import type { ClinicalGraphEdge } from "../api/case-visualization";

export type ClinicalScope = { mode: "visit" | "entity"; key: string };

// A full graph has no request scope. A paged graph has no usable rows until
// the response matches both the selected mode and its key.
export function clinicalRowsForScope(
  rows: ClinicalGraphEdge[], mode: ClinicalScope["mode"], key: string,
  loaded?: ClinicalScope | null,
) {
  if (!key || loaded === null || (loaded && (loaded.mode !== mode || loaded.key !== key))) return [];
  return rows.filter(row => mode === "visit"
    ? row.visitId === key
    : row.source === key || row.target === key);
}
