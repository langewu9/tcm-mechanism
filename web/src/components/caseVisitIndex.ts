import type { CaseGraphNode } from "../api/case-visualization";

const pfGroup = /^PF-[\da-f]{16}$/i;
const byNumber = new Intl.Collator("zh-CN", { numeric: true });

function caseKey(node?: CaseGraphNode, fallback?: string) {
  const stable = node?.properties["病例主标识"];
  const indexed = node?.properties["病例"];
  if (typeof stable === "string" && stable) return stable;
  return typeof indexed === "string" && indexed ? indexed : fallback;
}

// Number groups once across all pages of this task, before sorting visits
// for the picker. Never use a display number as a graph or document key.
export function indexCaseVisits(rows: CaseGraphNode[]) {
  const sourceOrder = (a: CaseGraphNode, b: CaseGraphNode) =>
    Number(a.properties["来源行"] ?? Infinity) - Number(b.properties["来源行"] ?? Infinity)
      || byNumber.compare(a.id, b.id);
  const visits = [...rows].sort(sourceOrder);
  const names = new Map<string, string>();
  for (const visit of visits) {
    const key = caseKey(visit);
    if (key && pfGroup.test(key) && !names.has(key)) {
      names.set(key, "PF-" + String(names.size + 1).padStart(3, "0"));
    }
  }
  const displayCase = (node?: CaseGraphNode, fallback?: string) => {
    const key = caseKey(node, fallback);
    return key && pfGroup.test(key) ? names.get(key) : key;
  };
  visits.sort((a, b) => byNumber.compare(displayCase(a) ?? "", displayCase(b) ?? "")
    || Number(a.properties["诊次序号"] ?? Infinity) - Number(b.properties["诊次序号"] ?? Infinity)
    || sourceOrder(a, b));
  return { visits, displayCase };
}

// The fibrosis import stores "fibrosis:<workbook digest>:<row>".
// The source file and row are already visible next to the original-record link.
export function graphSourceNumber(record: string | number | undefined, row: string | number | undefined) {
  if (!record || pfGroup.test(String(record))) return "";
  const match = /^fibrosis:[\da-f]{12}:(\d+)$/i.exec(String(record));
  if (!match) return String(record);
  return Number(match[1]) === Number(row) ? "" : match[1];
}
