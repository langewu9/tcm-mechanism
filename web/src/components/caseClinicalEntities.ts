import type { CaseGraphNode } from "../api/case-visualization";

// Each display group has one column, legend entry and colour. The source
// types stay distinct so a prescription never becomes a catalogue formula.
export const clinicalKinds = [
  { types: ["western_diagnosis", "tcm_diagnosis"], label: "病名", color: "#275590" },
  { types: ["symptom"], label: "症状", color: "#9e4867" },
  { types: ["syndrome"], label: "证型", color: "#744a96" },
  { types: ["treatment"], label: "治法", color: "#946514" },
  { types: ["prescription", "formula"], label: "方剂", color: "#b8492d" },
  { types: ["herb"], label: "药物", color: "#167ca8" },
];
export const kindByType = new Map(clinicalKinds.flatMap(kind =>
  kind.types.map(type => [type, kind] as const)));

// Some snapshots repeat standalone tongue/pulse observations in 辨证依据
// as symptoms. Limit this check to those labels, never herb or formula names.
const examLabels = [
  /^(?:舌象|舌质|舌苔|舌色|脉象)/u,
  /^舌[淡红绛紫暗黯白胖瘦嫩裂纹大边有齿痕斑点]+$/u,
  /^苔[白黄灰黑薄厚腻润滑干燥少剥净花腐微]+$/u,
  /^脉[浮沉迟数虚实滑涩弦细缓紧弱濡微洪大长短芤革牢伏动促结代散疾有无力略稍]+$/u,
];

export function isClinicalEntity(node?: Pick<CaseGraphNode, "type" | "label">) {
  if (!node || !kindByType.has(node.type)) return false;
  return node.type !== "symptom" || !examLabels.some(pattern => pattern.test(node.label.trim()));
}
