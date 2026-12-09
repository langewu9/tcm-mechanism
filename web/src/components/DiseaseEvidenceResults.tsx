import { Download, FileJson, Table2 } from "lucide-react";
import type { DiseaseEvidenceSearch } from "../api/catalog";
import { downloadText, encodeCsv } from "../utils/downloads";
import { PaginatedTable } from "./PaginatedTable";

const jsonDownload = (data: DiseaseEvidenceSearch) => downloadText(
  "disease-evidence-result.json",
  JSON.stringify(data, null, 2),
  "application/json;charset=utf-8",
);

const displayValue = (value: string | null | undefined, fallback = "—") => value?.trim() ? value : fallback;
const relationLabels: Record<string, string> = {
  disease_target: "疾病—靶点候选",
  disease_herb_target: "疾病—中药—靶点证据",
  disease_target_herb_context: "中药工作簿中的疾病—靶点上下文",
};
const relationLabel = (relationType: string, evidenceScope = "") => {
  if (evidenceScope === "confirmed_direct") return "已核验疾病—靶点";
  if (evidenceScope === "candidate_unreviewed") return "待核验疾病—靶点候选";
  if (evidenceScope === "herb_workbook_context") return "中药工作簿上下文";
  if (evidenceScope === "herb_disease_context") return "疾病—中药—靶点来源关系";
  return relationLabels[relationType] ?? displayValue(relationType);
};

const evidenceLinks = (details: DiseaseEvidenceSearch["relations"][number]["evidenceDetails"]) => {
  if (!details) return "—";
  const links = [
    details.ctdDiseaseUrl ? <a key="disease" href={details.ctdDiseaseUrl} target="_blank" rel="noreferrer">CTD 疾病</a> : null,
    details.ctdGeneUrl ? <a key="gene" href={details.ctdGeneUrl} target="_blank" rel="noreferrer">CTD 基因</a> : null,
    ...(details.pubMedIds ?? []).slice(0, 5).map((pmid) => <a key={pmid} href={`https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(pmid)}/`} target="_blank" rel="noreferrer">PMID {pmid}</a>),
  ].filter(Boolean);
  return <span className="disease-evidence-links">
    {details.directEvidence ? <span>{details.directEvidence}</span> : null}
    {links.length ? <span>{links}</span> : null}
    {!details.directEvidence && links.length === 0 ? "—" : null}
  </span>;
};

export function DiseaseEvidenceResults({ data }: { data: DiseaseEvidenceSearch }) {
  const entities = [
    ...data.matches.map((entity) => ({ kind: "疾病", entity })),
    ...data.herbs.map((entity) => ({ kind: "中药", entity })),
    ...data.targets.map((entity) => ({ kind: "靶点", entity })),
  ];

  function downloadCsv(filename: string, headers: string[], rows: Array<Array<string | number | null>>) {
    downloadText(filename, encodeCsv(headers, rows), "text/csv;charset=utf-8");
  }

  return <>
    <div className="panel-header">
      <div>
        <h3 className="section-title-sm">疾病关联证据</h3>
        <p className="section-help">检索词：{data.query} · 匹配到 {data.counts.diseases} 个疾病实体</p>
      </div>
    </div>
    <div className="case-form-fields">
      {data.dataQuality?.map((item) => <div className="notice-info" key={item.version}><p>{item.source.toUpperCase()}：已核验 {item.verifiedTargetIds.toLocaleString()} 个靶点编号，{item.quarantinedRows.toLocaleString()} 条来源记录待复核。</p><details><summary>数据范围与版本</summary><p>{item.message}</p><span style={{ overflowWrap: "anywhere" }}>{item.source} · {item.version}</span></details></div>)}

      <div className="np-metrics">
        <div><span>匹配疾病</span><strong>{data.counts.diseases}</strong></div>
        <div><span>关联中药</span><strong>{data.counts.herbs}</strong></div>
        <div><span>已核验直接靶点</span><strong>{data.counts.confirmedTargets}</strong></div>
        <div><span>待核验靶点候选</span><strong>{data.counts.candidateTargets}</strong></div>
      </div>
      <p className="notice-info">另有 {data.counts.herbContextTargets.toLocaleString()} 个靶点实体来自中药工作簿上下文。候选关系和中药上下文只作为来源线索展示，不计入已核验疾病靶点；关系明细共 {data.counts.links.toLocaleString()} 条。</p>

      {data.expandedQueries.length > 0 && <p className="notice-info">
        整词疾病别名表（{data.aliasSource} @ {data.aliasSourceCommit}）本次检索词：{data.expandedQueries.join("、")}。只按完整名称查询对应别名，来源实体仍分别保留，不会自动并入疾病亚型。
      </p>}
      {data.ambiguous && <p className="notice-warning">检索词命中多个疾病实体，可能包含不同疾病或同名记录。下表分别保留数据库 ID、稳定标识和来源，不自动合并；若名称相同，可按 ID 区分。</p>}
      {data.matches.length === 0 ? <div className="empty-state">
        <strong>没有匹配的疾病实体</strong>
        <p>当前启用来源中没有找到该名称对应的疾病记录。</p>
      </div> : data.links.length === 0 && data.relations.length === 0 ? <div className="empty-state">
        <strong>疾病实体已找到，但没有返回关联证据</strong>
        <p>这表示当前启用来源没有可展示的疾病关联记录，不代表存在未展示的中药或靶点关系。</p>
      </div> : null}

      {data.truncated && <p className="notice-warning">
        关联计数按本次匹配到的疾病实体汇总全部有效来源；关系明细展示 {data.limits.returnedRelations.toLocaleString()} / {data.counts.relations.toLocaleString()} 条，导出明细也受此展示上限影响。疾病匹配最多展示 {data.limits.maxMatches} 个来源实体。
      </p>}

      <div className="download-panel">
        <button type="button" disabled={!data.links.length} onClick={() => downloadCsv(
          "disease-evidence-links.csv",
          ["疾病", "中药", "靶点", "关系类型", "证据范围", "来源库", "来源版本", "原始记录号"],
          data.links.map((row) => [row.disease, row.herb, row.target, row.relationType, row.evidenceScopeLabel ?? "", row.sourceSlug, row.sourceVersion, row.sourceRecordId]),
        )}><Table2 size={15} />导出关联 CSV</button>
        <button type="button" disabled={!data.relations.length} onClick={() => downloadCsv(
          "disease-evidence-relations.csv",
          ["主体", "主体类型", "客体", "客体类型", "关系类型", "证据范围", "证据类型", "直接证据", "CTD 疾病编号", "NCBI Gene ID", "PubMed ID", "来源库", "来源版本", "原始记录号", "分值"],
          data.relations.map((row) => [row.subject, row.subjectType, row.object, row.objectType, row.relationType, row.evidenceScopeLabel ?? "", row.evidenceType, row.evidenceDetails?.directEvidence ?? "", row.evidenceDetails?.ctdDiseaseId ?? "", row.evidenceDetails?.ncbiGeneId ?? "", (row.evidenceDetails?.pubMedIds ?? []).join("|"), row.sourceSlug, row.sourceVersion, row.sourceRecordId, row.score]),
        )}><Download size={15} />导出关系来源 CSV</button>
        <button type="button" disabled={!entities.length} onClick={() => downloadCsv(
          "disease-evidence-entities.csv",
          ["实体类型", "数据库 ID", "稳定标识", "名称", "来源库", "来源版本"],
          entities.map(({ kind, entity }) => [kind, entity.id, entity.stableId, entity.label, entity.sourceSlug, entity.sourceVersion]),
        )}><Table2 size={15} />导出实体来源 CSV</button>
        <button type="button" onClick={() => jsonDownload(data)}><FileJson size={15} />导出完整 JSON</button>
      </div>
      <p className="section-help">CSV 使用本次接口返回的数据，并对可能触发公式的单元格做转义。JSON 保留本次完整响应。</p>
    </div>

    {data.matches.length > 0 && <PaginatedTable
      rows={data.matches}
      label="匹配疾病实体"
      headers={["名称", "数据库 ID", "稳定标识", "来源库", "来源版本"]}
      rowKey={(row, index) => `${row.id}-${index}`}
      renderCells={(row) => <><td>{displayValue(row.label)}</td><td>{row.id}</td><td>{displayValue(row.stableId)}</td><td>{displayValue(row.sourceSlug, "未登记")}</td><td>{displayValue(row.sourceVersion, "未登记")}</td></>}
    />}

    {data.links.length > 0 && <PaginatedTable
      rows={data.links}
      label="疾病中药靶点关联"
      headers={["疾病", "中药", "靶点", "关系", "证据范围", "来源库", "来源版本", "原始记录号"]}
      rowKey={(row, index) => `${row.sourceSlug}-${row.sourceVersion}-${row.sourceRecordId}-${index}`}
      renderCells={(row) => <><td>{displayValue(row.disease)}</td><td>{displayValue(row.herb)}</td><td>{displayValue(row.target)}</td><td>{relationLabel(row.relationType, row.evidenceScope)}</td><td>{displayValue(row.evidenceScopeLabel)}</td><td>{displayValue(row.sourceSlug, "未登记")}</td><td>{displayValue(row.sourceVersion, "未登记")}</td><td>{displayValue(row.sourceRecordId, "未登记")}</td></>}
    />}

    {(data.herbs.length > 0 || data.targets.length > 0) && <PaginatedTable
      rows={[
        ...data.herbs.map((entity) => ({ kind: "中药", entity })),
        ...data.targets.map((entity) => ({ kind: "靶点", entity })),
      ]}
      label="关联中药与靶点实体"
      headers={["类型", "名称", "数据库 ID", "稳定标识", "来源库", "来源版本"]}
      rowKey={(row, index) => `${row.kind}-${row.entity.id}-${index}`}
      renderCells={(row) => <><td>{row.kind}</td><td>{displayValue(row.entity.label)}</td><td>{row.entity.id}</td><td>{displayValue(row.entity.stableId)}</td><td>{displayValue(row.entity.sourceSlug, "未登记")}</td><td>{displayValue(row.entity.sourceVersion, "未登记")}</td></>}
    />}

    {data.relations.length > 0 && <PaginatedTable
      rows={data.relations}
      label="疾病关系来源记录"
      headers={["主体", "关系", "客体", "证据范围", "证据类型", "文献与数据库记录", "来源库", "来源版本", "原始记录号", "分值"]}
      rowKey={(row, index) => `${row.sourceSlug}-${row.sourceVersion}-${row.sourceRecordId}-${index}`}
      renderCells={(row) => <><td>{displayValue(row.subject)}</td><td>{relationLabel(row.relationType, row.evidenceScope ?? "")}</td><td>{displayValue(row.object)}</td><td>{displayValue(row.evidenceScopeLabel)}</td><td>{displayValue(row.evidenceType)}</td><td>{evidenceLinks(row.evidenceDetails)}</td><td>{displayValue(row.sourceSlug, "未登记")}</td><td>{displayValue(row.sourceVersion, "未登记")}</td><td>{displayValue(row.sourceRecordId, "未登记")}</td><td>{row.score ?? "—"}</td></>}
    />}

    <details className="raw-details">
      <summary>查看本次完整原始响应</summary>
      <pre style={{ maxHeight: "32rem", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(data, null, 2)}</pre>
    </details>
  </>;
}
