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
