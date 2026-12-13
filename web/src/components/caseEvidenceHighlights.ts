import { kindByType } from "./caseClinicalEntities";

// Names mirror the import schemas. Narrative and combined prescription fields
// are places to LOOK for names, not lists of names in their own right.
const fieldsByType = {
  western_diagnosis: ["西医病名", "西医诊断", "疾病名称", "疾病分型", "疾病（西医）", "第一西医诊断"],
  tcm_diagnosis: ["中医病名", "中医诊断", "病名", "疾病（中医）", "第一中医诊断"],
  symptom: ["症状", "症状标签", "主诉", "主诉症状", "临床表现", "主要症状体征", "刻下症"],
  syndrome: ["证型", "证候", "中医证型（原文）", "第一中医证型", "辨证"],
  treatment: ["治法", "治则", "治法治则", "治法/治则"],
  formula: ["方剂", "方剂名称", "识别方剂"],
  herb: ["药物", "中药", "药物标签", "具体药物", "用药"],
};
type FieldType = keyof typeof fieldsByType;
type Category = NonNullable<ReturnType<typeof kindByType.get>>;
type SourceRange = { start: number; end: number; category: Category };
const fieldTypes = new Map(Object.entries(fieldsByType).flatMap(([type, labels]) =>
  labels.map(label => [label, type as FieldType] as const)));
const prescription = new Set(["处方", "方药", "方药（含剂量）", "中药处方内容", "处方与药物原文", "本诊方药节选"]);
const narrative = new Set(["现病史", "病程及现病史", "主诉与现病史", "复诊记录", "本诊记录", "诊断与辨证", "原始医案文本"]);

// Small literal vocabulary, intentionally not a classifier or a synonym table.
// Do not populate it from search questions, case titles or generated answers.
const vocabulary: Record<FieldType, string[]> = {
  western_diagnosis: ["肺纤维化", "肺间质纤维化", "特发性肺纤维化", "特发性肺间质纤维化", "间质性肺病", "咽炎", "慢性咽炎", "慢性胃炎"],
  tcm_diagnosis: ["肺痿", "中风"],
  symptom: ["干咳", "气短", "气促", "呼吸困难", "乏力", "疲乏", "疲倦", "咳嗽", "胸闷", "口干", "咳痰",
    "纳差", "食欲不振", "食少", "腹胀", "胃胀", "便秘", "大便干结", "失眠", "睡眠差", "寐差", "睡眠不佳",
    "胸痛", "发热", "痰少", "干呕", "头晕", "口苦", "出汗", "咯血", "咽干", "恶心", "心悸", "咽痛", "咽痒", "喘息", "盗汗"],
  syndrome: ["肺气虚证", "气阴两虚证", "肺肾亏虚证", "肺阴虚证"],
  treatment: ["补益肺气", "益气养阴", "补益肺肾", "养阴润肺"],
  formula: ["麦门冬汤", "生脉散", "补中益气汤", "四君子汤", "六君子汤", "百合固金汤"],
  herb: ["黄芪", "炙黄芪", "生黄芪", "麦冬", "麦门冬", "炙甘草", "甘草", "太子参", "山药", "五味子", "百合", "沙参", "茯苓", "桔梗", "陈皮", "党参"],
};

const negated = /否认|否定|无|未|没有|不(?!振|佳)|非|阴性|排除|除外|停|去|禁|忌|暂缓|[（(]\s*[-－−–]\s*[）)]/u;
const uncertain = /疑|考虑|似有|尚待|待诊|倾向|有待|待核|难以确定|可能|待查|待定|待排|待明确|拟|或|若|假如|建议|提示|[?？]/u;
const outOfScope = /既往|曾|家族|姓名|模型回答|来源医生|医嘱|前诊|上诊|史|…|\.{3}/u;
const otherSubject = /家属|家人|亲属|亲戚|陪诊|陪同|同住|他人|父亲|母亲|父母|祖父|祖母|爸|妈|儿子|女儿|子女|配偶|妻子|丈夫|兄弟|姐妹|[父母兄弟姐妹](?:有|患|诉|曾|出现)/u;
const patient = /^\s*(?:患者|病人|本人|患儿)/u;
const affirmative = /^\s*(?:患者|病人|本人|患儿)?(?:仍有|现有|另有|有|出现|伴有|伴|主诉|诉|自诉|可见|症见|确诊|诊断为|证属|治以|予以|给予|服用|仍用)/u;
const clauseBoundary = /[，,。；;！!？?\r\n]+|(?<![.\d])\.(?!\.)|但是|然而|但|而(?:有|见|伴)|$/gu;
function affirmativeClauses(text: string, visit: (clause: string, offset: number) => void) {
  // Keep 、 lists together. A bare continuation after a comma inherits the
  // previous qualifier until a clear affirmative cue or a sentence boundary.
  let from = 0, qualified = false, nonPatient = false;
  for (const stop of text.matchAll(clauseBoundary)) {
    const clause = text.slice(from, stop.index);
    if (patient.test(clause)) nonPatient = false;
    if (otherSubject.test(clause)) nonPatient = true;
    if (affirmative.test(clause)) qualified = false;
    if (negated.test(clause) || uncertain.test(clause) || outOfScope.test(clause) || /[?？]/u.test(stop[0])) qualified = true;
    if (clause && !nonPatient && !qualified) visit(clause, from);
    if (!/^[，,]+$/u.test(stop[0])) qualified = false;
    if (/[。；;！!？?\r\n.]/u.test(stop[0])) nonPatient = false;
    from = stop.index + stop[0].length;
  }
}

const dose = /(?:各)?\s*\d+(?:\.\d+)?\s*(?:毫克|克|mg|g|钱|两|枚|片|粒)$/iu;
const instructions = /每日|每天|每次|每服|每剂|[一二三四五六七八九十两]剂|煎|饭|餐|服|分次|用法|用量|疗程|遵嘱|暂缺|缺失|缺项|空白|待补|未填|常规|适量|酌情|同上/u;
function candidates(fields: Record<string, string>) {
  const terms = new Map<string, Category | null>();
  function register(word: string, type: FieldType) {
    const kind = kindByType.get(type)!;
    if (terms.has(word) && terms.get(word) !== kind) terms.set(word, null);
    else terms.set(word, kind);
  }
  for (const [type, words] of Object.entries(vocabulary)) {
    for (const word of words) register(word, type as FieldType);
  }
  // Count conflicting declarations even when one field is too broad to
  // introduce a term. The result must not depend on JSON property order.
  const declared = new Map<string, Category>();
  const fixedTerms = [...terms.keys()];
  for (const [label, value] of Object.entries(fields)) {
    const type = fieldTypes.get(label);
    if (!type || typeof value !== "string" || !value || value.length > 256) continue;
    // Only dedicated, typed name columns can add a new literal. A complaint
    // or combined prescription can be an entire sentence, even without commas.
    affirmativeClauses(value, clause => {
      for (const item of clause.split(/[、|/＋+]/u)) {
        const word = (type === "herb" ? item.trim().replace(dose, "") : item).trim();
        if (!/^\p{Script=Han}{2,14}$/u.test(word)) continue;
        const kind = kindByType.get(type)!;
        if (declared.has(word) && declared.get(word) !== kind) terms.set(word, null);
        declared.set(word, kind);
        if (terms.has(word)) { register(word, type); continue; }
        if (/^(?:患者|反复|出现|活动|服用|给予|治疗|伴|予|用|加|诊断|辨为|治以|方用)|(?:加减|明显|加重|好转|减轻|缓解|余年|个月|天|周|月|年|记录|情况|正常|同前|原方|自拟方)$/u.test(word)) continue;
        if (type === "symptom" && label !== "症状标签") continue;
        if (type.endsWith("_diagnosis") && !/[病症炎癌瘤化痛痿风痹喘咳嗽证损伤]$/u.test(word)) continue;
        if (type === "syndrome" && !word.endsWith("证")) continue;
        if (type === "treatment" && !/^\p{Script=Han}{4}$/u.test(word)) continue;
        if (type === "formula" && !/[汤丸散饮方膏丹]$/u.test(word)) continue;
        if (type === "herb") {
          // Free-text medication columns commonly contain advice or dosing
          // instructions. Only explicit tags or individually dosed names can
          // extend the literal vocabulary; never treat a whole order as a drug.
          if (word.length > 5 || instructions.test(word)) continue;
          if (label !== "药物标签" && !(label === "具体药物" && dose.test(item.trim()))) continue;
        }
        // Avoid replacing a short, well-defined term with an entire narrative
        // fragment containing it (e.g. an unpunctuated treatment history).
        if (fixedTerms.some(term => word.includes(term))) continue;
        register(word, type);
      }
    });
  }
  return terms;
}

// Boundaries are checked on the actual source, without changing any offsets.
// A shorter known drug name inside an unrecognised compound is not a match.
const beforeTerm = /(?:^|[、：:；;与及和并伴有见诉为属用予加含后仍现感觉以\s+＋/]|患者|方中|反复|间断|夜间|偶发|时发|持续|诊断|治法|使用)$/u;
const afterTerm = /^(?:$|[、与及和并伴兼为等\s+＋/（(]|各?\s*\d|[一二三四五六七八九十两数]+(?:天|日|周|个?月|年)|明显|加重|减轻|缓解|反复|持续|加减|较前|为主)/u;

function entityRanges(text: string, fields: Record<string, string> = {}): SourceRange[] {
  const terms = candidates(fields ?? {});
  // Only validated Han literals enter this pattern. Longest first prevents
  // colouring 甘草 inside 炙甘草, or a herb inside a named formula.
  const pattern = new RegExp([...terms.keys()].sort((a, b) => b.length - a.length).join("|"), "gu");
  const ranges: SourceRange[] = [];
  // A single saved line may contain several labelled sections. Keep the
  // offsets in the original string, and never let a heading leak into the next.
  const boundaries = /[\r\n]|[，,。；;](?=\s*(?:【|[^，,。；;：:\r\n]{1,24}[：:]))|$/gu;
  let from = 0;
  for (const stop of text.matchAll(boundaries)) {
    const lineStart = from;
    const line = text.slice(lineStart, stop.index);
    from = stop.index + stop[0].length;
    if (!line) continue;
    const heading = /^\s*(?:【([^】]{1,24})】|([^，,。；;：:]{1,24})[：:])/u.exec(line);
    const label = (heading?.[1] ?? heading?.[2] ?? "").trim();
    const type = fieldTypes.get(label);
    if (label && !type && !prescription.has(label) && !narrative.has(label)) continue;
    const prefix = heading?.[0].length ?? 0;
    const supported = new Set<string>();
    const saved = fields?.[label];
    if (typeof saved === "string") affirmativeClauses(saved, clause => {
      for (const hit of clause.matchAll(pattern)) supported.add(hit[0]);
    });
    affirmativeClauses(line.slice(prefix), (clause, offset) => {
      for (const hit of clause.matchAll(pattern)) {
        const word = hit[0];
        const category = terms.get(word);
        if (!category || (type && kindByType.get(type) !== category)) continue;
        if (prescription.has(label) && !category.types.some(t => t === "formula" || t === "herb")) continue;
        if (fields && Object.hasOwn(fields, label) && !supported.has(word)) continue;
        if (!beforeTerm.test(clause.slice(0, hit.index)) || !afterTerm.test(clause.slice(hit.index + word.length))) continue;
        const start = lineStart + prefix + offset + hit.index;
        ranges.push({ start, end: start + word.length, category });
      }
    });
  }
  return ranges;
}

function locateQuote(text: string, quote: string) {
  if (!quote.trim()) return -1;
  const first = text.indexOf(quote);
  if (first < 0 || first === text.lastIndexOf(quote)) return first;
  let exactLine = -1;
  for (const line of text.matchAll(/[^\r\n]+/gu)) {
    if (line[0].trim() !== quote) continue;
    if (exactLine >= 0) return -1;
    exactLine = line.index + line[0].indexOf(quote);
  }
  return exactLine;
}

export function decorateReferenceExcerpt(text: string, fields: Record<string, string> | undefined, options: {
  showColors?: boolean; quote?: string;
} = {}) {
  const ranges = options.showColors ? entityRanges(text, fields) : [];
  const quote = options.quote ?? "";
  const qStart = locateQuote(text, quote);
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
