import { kindByType } from "./caseClinicalEntities";

const fieldTypes = new Map<string, string>([
  ["西医病名", "western_diagnosis"], ["中医病名", "tcm_diagnosis"], ["病名", "tcm_diagnosis"],
  ["疾病名称", "western_diagnosis"], ["西医诊断", "western_diagnosis"], ["中医诊断", "tcm_diagnosis"],
  ["主诉", "symptom"], ["主诉症状", "symptom"], ["症状", "symptom"], ["临床表现", "symptom"],
  ["证型", "syndrome"], ["证候", "syndrome"], ["中医证型（原文）", "syndrome"], ["第一中医证型", "syndrome"],
  ["治法", "treatment"], ["治则", "treatment"], ["治法治则", "treatment"], ["治法/治则", "treatment"],
  ["方剂", "formula"], ["方剂名称", "formula"], ["识别方剂", "formula"],
  ["药物", "herb"], ["中药", "herb"], ["具体药物", "herb"], ["用药", "herb"], ["方药（含剂量）", "herb"],
]);

type Category = NonNullable<ReturnType<typeof kindByType.get>>;
type SourceRange = { start: number; end: number; category: Category };

function labelledRanges(text: string, fields: Record<string, string> = {}): SourceRange[] {
  const ranges: SourceRange[] = [];
  for (const match of text.matchAll(/^([^：:\r\n]{1,24})[：:]([^\r\n]*)/gm)) {
    const label = match[1].trim();
    const category = kindByType.get(fieldTypes.get(label) ?? "");
    const savedValue = fields[label];
    const value = typeof savedValue === "string" ? savedValue.trim() : "";
    const raw = match[2].trim();
    // Match the full labelled field from this same saved record. Never colour
    // an unlabelled mention, a derived guess, or a clipped excerpt fragment.
    if (!category || !value || value !== raw || /(?:…|\.{3})$/.test(raw) || raw === "未记录" || raw === "不详") continue;
    const start = match.index + match[0].length - match[2].length + (match[2].length - match[2].trimStart().length);
    ranges.push({ start, end: start + raw.length, category });
  }
  return ranges;
}

export function decorateReferenceExcerpt(text: string, fields: Record<string, string> | undefined, options: {
  showColors?: boolean; quote?: string;
} = {}) {
  const ranges = options.showColors ? labelledRanges(text, fields) : [];
  const quote = options.quote ?? "";
  const qStart = quote ? text.indexOf(quote) : -1;
  const qEnd = qStart >= 0 ? qStart + quote.length : -1;
  const boundaries = [...new Set([
    0, text.length, ...ranges.flatMap(range => [range.start, range.end]),
    ...(qStart >= 0 ? [qStart, qEnd] : []),
  ])].sort((a, b) => a - b);
  let rangeIndex = 0;
  const segments = boundaries.slice(0, -1).map((start, i) => {
    const end = boundaries[i + 1];
    while (ranges[rangeIndex] && ranges[rangeIndex].end <= start) rangeIndex += 1;
    const next = ranges[rangeIndex];
    return {
      start, text: text.slice(start, end),
      category: next && next.start <= start && end <= next.end ? next.category : undefined,
      quoted: qStart >= 0 && qStart <= start && end <= qEnd,
    };
  });
  const legend = [...new Set(ranges.map(({ category }) => category))];
  return { legend, segments };
}
