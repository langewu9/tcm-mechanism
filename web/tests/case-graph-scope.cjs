const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");

function load(file, api = {}) {
  const text = fs.readFileSync(path.join(__dirname, "..", "src", file), "utf8");
  const { outputText } = ts.transpileModule(text, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  const exports = {};
  new Function("exports", "require", outputText)(exports, () => api);
  return exports;
}

const { clinicalRowsForScope } = load("components/caseClinicalScope.ts");
const { clinicalKinds, isClinicalEntity, kindByType } = load("components/caseClinicalEntities.ts");
assert.deepEqual(clinicalKinds.map(group => group.label), ["病名", "症状", "证型", "治法", "方剂", "药物"]);
assert.equal(new Set(clinicalKinds.map(group => group.color)).size, 6);
assert.equal(kindByType.get("formula"), kindByType.get("prescription"));
assert.equal(kindByType.get("western_diagnosis"), kindByType.get("tcm_diagnosis"));
for (const type of ["case", "visit", "tongue", "pulse", "unknown"]) {
  assert.equal(isClinicalEntity({ type, label: "示例" }), false);
}
for (const label of ["舌质暗", "苔白", "舌苔薄黄", "舌淡红", "脉弦细"]) {
  assert.equal(isClinicalEntity({ type: "symptom", label }), false);
}
assert.equal(isClinicalEntity(undefined), false);
for (const label of ["咳嗽", "气促", "舌痛", "脉搏加快"]) {
  assert.equal(isClinicalEntity({ type: "symptom", label }), true);
}
assert.equal(isClinicalEntity({ type: "herb", label: "白花蛇舌草" }), true);

const { indexCaseVisits, graphSourceNumber } = load("components/caseVisitIndex.ts");
const firstGroup = "PF-ffffffffffffffff";
const nextGroup = "PF-01d0123456789abc";
const visit = (id, row, ordinal, group, field = "病例主标识") => ({
  id, properties: { 来源行: row, 诊次序号: ordinal, [field]: group },
});
const followUp = visit("visit:00003", 4, 2, firstGroup);
const initial = visit("visit:00001", 2, 1, firstGroup);
const another = visit("visit:00002", 3, 1, nextGroup, "病例");
const input = [followUp, another, initial];
const index = indexCaseVisits(input);
assert.deepEqual(index.visits.map(node => node.id), [initial.id, followUp.id, another.id]);
assert.deepEqual(index.visits.map(node => index.displayCase(node)), ["PF-001", "PF-001", "PF-002"]);
assert.deepEqual(indexCaseVisits([...input].reverse()).visits, index.visits);
assert.equal(index.displayCase(undefined, nextGroup), "PF-002");
assert.equal(index.displayCase(visit("v", 1, 1, "个人医案 25")), "个人医案 25");
assert.equal(indexCaseVisits([another]).displayCase(another), "PF-001");
assert.equal(indexCaseVisits([]).displayCase(initial), undefined);
assert.equal(input[0].properties["病例主标识"], firstGroup);
assert.equal(graphSourceNumber("fibrosis:deafbead1234:0002", 2), "");
assert.equal(graphSourceNumber("fibrosis:deafbead1234:0002", undefined), "0002");
assert.equal(graphSourceNumber("原表-123", 2), "原表-123");
assert.equal(graphSourceNumber(firstGroup, 2), "");

const first = { mode: "visit", key: "visit:1" };
const second = { mode: "visit", key: "visit:2" };
const basis = { visitId: first.key, type: "basis", source: "s", target: "a" };
const other = { ...basis, visitId: second.key, target: "b" };
const medication = { visitId: second.key, type: "composition", source: "p", target: "h" };
const rows = [basis, other, medication];

// No rows between switching the selection and receiving the new response, including a failed load.
assert.deepEqual(clinicalRowsForScope(rows, "visit", second.key, first), []);
assert.deepEqual(clinicalRowsForScope(rows, "visit", second.key, null), []);
assert.deepEqual(clinicalRowsForScope(rows, "visit", second.key, second), [other, medication]);
assert.deepEqual(clinicalRowsForScope(rows, "visit", first.key), [basis]);
assert.deepEqual(clinicalRowsForScope(rows, "entity", "s", first), []);
assert.deepEqual(clinicalRowsForScope(rows, "entity", "s", { mode: "entity", key: "s" }), [basis, other]);
assert.deepEqual(clinicalRowsForScope(rows, "entity", "h"), [medication]);

async function checkPages() {
  // A second visit for the first group arrives on a later page of the same task.
  const visits = Array.from({ length: 501 }, (_, i) =>
    visit("visit:" + i, i + 2, i === 500 ? 2 : 1, "PF-" + (i % 500).toString(16).padStart(16, "0")));
  const api = load("api/case-visualization.ts", {
    apiRequest: async url => {
      const offset = Number(new URL(url, "http://localhost").searchParams.get("offset"));
      return { taskId: 7, collection: "nodes", mode: "index", nodes: [], offset,
        results: visits.slice(offset, offset + 500), hasMore: offset + 500 < visits.length };
    },
  });
  const all = await api.getAllCaseGraphPages(7, "nodes", { mode: "index", entityType: "visit" });
  const fullIndex = indexCaseVisits(all.results);
  assert.equal(fullIndex.visits.length, 501);
  assert.equal(fullIndex.displayCase(fullIndex.visits[1]), "PF-001");
  assert.equal(fullIndex.displayCase(fullIndex.visits[500]), "PF-500");

  const page = { taskId: 7, collection: "clinicalEdges", ...second, results: [other], nodes: [], hasMore: true };
  const { getAllCaseGraphPages } = load("api/case-visualization.ts", {
    apiRequest: async url => url.includes("offset=0")
      ? { ...page, offset: 0 }
      : { ...page, ...first, offset: 1, results: [basis], hasMore: false },
  });
  await assert.rejects(getAllCaseGraphPages(7, "clinicalEdges", second), /范围不一致/);
}

checkPages().then(() => console.log("Case graph scope checks passed.")).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
