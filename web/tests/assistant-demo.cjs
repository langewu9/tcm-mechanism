const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");

// Keep this test offline. A new runtime dependency on an API or storage should fail it.
function load(relative, imports = {}) {
  const source = fs.readFileSync(path.resolve(__dirname, "../src/components", relative), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  const exports = {};
  new Function("exports", "require", outputText)(exports, key => {
    assert.ok(Object.hasOwn(imports, key), "Unexpected dependency " + key);
    return imports[key];
  });
  return exports;
}
const demo = load("assistant/assistantDemo.ts", { "../caseClinicalEntities": load("caseClinicalEntities.ts") });
const { samples, caseIds, questions, extractVisit, groupEntities, originalText, similarVisits, searchSamples } = demo;
const [first, second] = samples;
const labels = v => v.entities.map(e => e.label);
assert.equal(caseIds.length, 4);
assert.equal(samples.length, 5);
assert.equal(groupEntities(first).filter(g => g.items.length).length, 6);
assert.equal(first.entities.length, 11);
assert(!labels(first).includes("发热"));
assert(!labels(second).includes("炙甘草"));
assert(!labels(first).includes("甘草"));
assert.equal(second.entities.find(e => e.label === "麦冬").quote, "麦冬改为 9 g");
for (const visit of samples) {
  assert.deepEqual(extractVisit(visit.id, visit.stage, originalText(visit)), visit);
  for (const passage of visit.passages) {
    for (const item of passage.mentions) assert.equal(passage.text.slice(item.start, item.end), item.quote);
  }
}
const draft = extractVisit("临时", "初诊", "舌质暗，苔白，脉细。否认发热、喘息。干咳。干咳。炙甘草 3.5克。");
assert.deepEqual(labels(draft), ["干咳", "炙甘草"]);
assert.equal(draft.entities[1].dose, "3.5 克");
assert.equal(draft.passages[0].mentions.length, 3);
assert.equal(searchSamples("舌象").hits.length, 0);
assert.equal(searchSamples("发热").hits.length, 0);
assert.equal(searchSamples("PF-999").hits.length, 0);
assert.equal(searchSamples("PF-001 二诊").hits[0].visit, second);
assert.deepEqual(searchSamples(questions[0].text).hits.map(hit => hit.visit), samples.slice(0, 3));
assert.deepEqual(searchSamples(questions[1].text).hits.map(hit => hit.detail), ["3 g", "去除"]);
assert.deepEqual(searchSamples(questions[2].text).hits.map(hit => hit.value), ["6 g", "9 g", "8 g"]);
assert.deepEqual(similarVisits(first).hits.map(hit => hit.visit.id), ["PF-002", "PF-003", "PF-004"]);
assert(!samples.includes(draft));
console.log("PASS: offline extraction, six categories, evidence spans, visit isolation, grouped retrieval and dosing.");
