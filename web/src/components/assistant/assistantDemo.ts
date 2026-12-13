// Synthetic examples only. Neither the text entered here nor its matches are
// submitted to the research task API, written to the corpus or used to train a model.
import { clinicalKinds } from "../caseClinicalEntities";

const vocabulary = {
  western_diagnosis: ["肺纤维化"],
  tcm_diagnosis: ["肺痿"],
  syndrome: ["肺气虚证", "气阴两虚证", "肺肾亏虚证", "肺阴虚证"],
  symptom: ["干咳", "气短", "乏力", "口干", "咽干", "胸闷", "喘息", "盗汗", "发热", "咳嗽", "咳痰"],
  treatment: ["补益肺气", "益气养阴", "补益肺肾", "养阴润肺"],
  formula: ["示例方甲", "示例方乙", "示例方丙", "示例方丁"],
  herb: ["黄芪", "麦冬", "炙甘草", "甘草", "太子参", "山药", "五味子", "百合", "沙参", "茯苓", "桔梗", "陈皮", "党参"],
};

type Field = keyof typeof vocabulary;
export type Mention = {
  field: Field; label: string; quote: string; dose: string;
  section: string; start: number; end: number; key: string;
};
type Passage = { heading: string; text: string; mentions: Mention[] };
export type DemoVisit = {
  id: string; stage: string; passages: Passage[]; entities: Mention[];
};

const terms = new Map(Object.entries(vocabulary).flatMap(([field, words]) =>
  words.map(word => [word, field as Field] as const)));
// Longest first, so a processed herb isn't also identified as its base herb.
const pattern = new RegExp([...terms.keys()].sort((a, b) => b.length - a.length).join("|"), "gu");
const negated = /(?:无|否认|未见|未诉|不伴|未用|去掉|去|停用|停服|减去|停)(?:[^，。；、\s]+、)*$/u;
const dosePattern = /^(?:改为|调整为|改用)?\s*(\d+(?:\.\d+)?)\s*(mg|g|克|枚|片|钱|毫克)/iu;

function matchPassage(heading: string, text: string): Passage {
  const mentions: Mention[] = [];
  for (const match of text.matchAll(pattern)) {
    const label = match[0];
    const start = match.index;
    if (negated.test(text.slice(0, start).trimEnd())) continue;
    const field = terms.get(label)!;
    const amount = field === "herb" ? dosePattern.exec(text.slice(start + label.length)) : null;
    const quote = label + (amount?.[0] ?? "");
    const dose = amount ? amount[1] + " " + amount[2] : "";
    mentions.push({ field, label, quote, dose, section: heading, start, end: start + quote.length, key: label + dose });
  }
  return { heading, text, mentions };
}

export function extractVisit(id: string, stage: string, original: string): DemoVisit {
  const passages = original.split(/\r?\n/u).filter(line => line.trim()).map(line => {
    const match = /^【([^】]{1,30})】(.*)$/u.exec(line);
    return match ? matchPassage(match[1], match[2]) : matchPassage("本诊原文", line);
  });
  const unique = new Map<string, Mention>();
  for (const passage of passages) {
    for (const item of passage.mentions) if (!unique.has(item.key)) unique.set(item.key, item);
  }
  return { id, stage, passages, entities: [...unique.values()] };
}

export function originalText(visit: DemoVisit) {
  return visit.passages.map(({ heading, text }) => "【" + heading + "】" + text).join("\n");
}

function sample(id: string, stage: string, symptoms: string, diagnosis: string, prescription: string) {
  return extractVisit(id, stage, [
    (stage === "初诊" ? "【主诉与现病史】" : "【复诊记录】") + symptoms,
    "【诊断与辨证】" + diagnosis, "【本诊方药节选】" + prescription,
  ].join("\n"));
}

export const samples = [
  sample("PF-001", "初诊", "干咳两个月，活动后气短，伴乏力。无发热。",
    "西医诊断为肺纤维化，中医病名为肺痿。辨为肺气虚证，治以补益肺气。",
    "予示例方甲加减。方中有黄芪 10 g、麦冬 6 g、炙甘草 3 g。"),
  sample("PF-001", "二诊", "干咳较前减轻，活动后仍有气短，乏力已缓解。",
    "肺纤维化复诊，中医病名为肺痿。仍辨为肺气虚证，治以补益肺气。",
    "仍用示例方甲加减。黄芪 10 g，麦冬改为 9 g，去炙甘草。"),
  sample("PF-002", "初诊", "干咳三周，行走后气短，伴口干。",
    "西医诊断为肺纤维化，中医病名为肺痿。证属气阴两虚证，治以益气养阴。",
    "用示例方乙。方中有太子参 9 g、麦冬 8 g、五味子 3 g。"),
  sample("PF-003", "初诊", "气短反复，伴乏力、胸闷，无干咳。",
    "西医病名为肺纤维化，中医病名为肺痿。辨为肺肾亏虚证，治以补益肺肾。",
    "用示例方丙。处方节选为山药 10 g、五味子 3 g。"),
  sample("PF-004", "初诊", "干咳伴咽干一月，时有盗汗，无气短。",
    "诊断为肺纤维化，中医病名为肺痿。证属肺阴虚证，治以养阴润肺。",
    "用示例方丁。方中有沙参 9 g、百合 9 g。"),
];

export const caseIds = [...new Set(samples.map(visit => visit.id))];
export const questions = [
  { label: "症状与证型", text: "同时有干咳、气短的医案，记录了哪些证型？" },
  { label: "复诊方药变化", text: "PF-001 二诊的方药和初诊相比有哪些变化？" },
  { label: "药物与剂量", text: "哪些诊次用了麦冬？原文记录的剂量是多少？" },
];

export function groupEntities(visit: DemoVisit) {
  return clinicalKinds.map(kind => ({
    ...kind, items: visit.entities.filter(e => kind.types.includes(e.field)),
  }));
}

export function labels(visit: DemoVisit, field: Field) {
  return visit.entities.filter(e => e.field === field).map(e => e.label);
}

export type Hit = { visit: DemoVisit; value: string; detail: string };
export type Answer = {
  hits: Hit[]; columns: [string, string]; highlights: string[];
  description: string; comparison?: boolean;
};

export function similarVisits(current: DemoVisit): Answer {
  const symptoms = labels(current, "symptom");
  const hits = samples.filter(v => v.id !== current.id).map(visit => ({
    visit, common: labels(visit, "symptom").filter(key => symptoms.includes(key)),
  })).filter(item => item.common.length).sort((a, b) => b.common.length - a.common.length)
    .map(({ visit, common }) => ({ visit, value: common.join("、"), detail: labels(visit, "syndrome").join("、") }));
  return {
    hits, columns: ["共有症状", "证型"], highlights: symptoms,
    description: "按共有症状数量排序，排除本病例其他诊次。共同记录的症状为",
  };
}

export function searchSamples(question: string): Answer {
  const query = question.trim();
  const id = query.match(/PF-\d+/i)?.[0].toUpperCase();
  const keys = [...new Set(Array.from(query.matchAll(pattern), match => match[0]))];
  const stage = /初诊|首诊/u.test(query) ? "初诊" : /二诊|复诊/u.test(query) ? "二诊" : "";
  const drug = keys.find(key => terms.get(key) === "herb");
  const amount = (v: DemoVisit, key: string) => v.entities.find(e => e.label === key)?.dose;
  if (id === "PF-001" && /变化|相比|加减|对比/u.test(query) && !drug) {
    return {
      hits: samples.filter(v => v.id === id).map(visit => ({
        visit, value: amount(visit, "麦冬")!, detail: amount(visit, "炙甘草") ?? "去除",
      })),
      columns: ["麦冬", "炙甘草"], highlights: ["麦冬", "炙甘草", "黄芪", "示例方甲"],
      comparison: true, description: "两诊都记录示例方甲。麦冬用量分别为",
    };
  }
  const kind = /治法|治则/u.test(query) ? "treatment" : /方剂|方药|处方/u.test(query) ? "formula" : "syndrome";
  const title = { syndrome: "证型", treatment: "治法", formula: "方剂" }[kind];
  const secondary = drug || kind === "syndrome" ? "formula" : "syndrome";
  const matches = samples.filter(v => (id || keys.length || stage) && (!id || id === v.id)
    && (!stage || v.stage === stage) && keys.every(key => v.entities.some(e => e.label === key)));
  const hits = matches.map(visit => ({
    visit, value: drug ? amount(visit, drug) ?? "未标剂量" : labels(visit, kind).join("、"),
    detail: labels(visit, secondary).join("、"),
  }));
  return {
    hits, columns: [drug ? drug + "用量" : title, secondary === "formula" ? "本诊方剂" : "证型"],
    highlights: drug ? keys : [...keys, ...hits.map(hit => hit.value)],
    description: drug ? "命中诊次中的" + drug + "用量为"
      : (keys.length ? "记录了“" + keys.join("”和“") + "”的医案中，" : "这些医案中，") + title + "包括",
  };
}
