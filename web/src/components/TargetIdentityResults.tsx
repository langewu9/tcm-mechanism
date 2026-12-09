import type { GeneMappedProteinOverlap, NetworkPharmacologyResult, TargetIdentityOverlap, TargetIdentityRecord } from "../api/network";
import { downloadText, encodeCsv } from "../utils/downloads";

type IdentitySide = NonNullable<NonNullable<NetworkPharmacologyResult["targetIdentity"]>["herb"]>;

function sideCounts(side: IdentitySide) {
  const entries = Object.entries(side.statuses ?? {});
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  const verified = side.statuses?.verified ?? side.verifiedRecords;
  const pending = entries.length
    ? entries.reduce((sum, [status, count]) => sum + (status === "verified" ? 0 : count), 0)
    : side.pendingRecords;
  return {
    records: entries.length ? total : side.records,
    verified,
    pending,
    candidate: side.statuses?.candidate ?? 0,
    needsReview: (side.statuses?.ambiguous ?? 0) + (side.statuses?.conflict ?? 0) + (side.statuses?.unmapped ?? 0),
    breakdown: entries.filter(([status]) => status !== "verified"),
    summaryMismatch: entries.length > 0 && (
      total !== side.records || verified !== side.verifiedRecords || pending !== side.pendingRecords || total !== verified + pending
    ),
  };
}

function records(items: TargetIdentityRecord[]) {
  return items.map(item => {
    const taxon = item.taxonEvidence?.taxon === "9606"
      ? `物种 Homo sapiens${item.taxonEvidence.basis === "user_confirmed_all_records_human" ? "（来源范围由用户确认）" : "（来源字段）"}`
      : `原始物种 ${item.originalTaxon === "unknown" ? "未提供" : item.originalTaxon}`;
    return `${item.label} · ${item.source} #${item.entityId} · ${item.status === "verified" ? "身份已确证" : "身份待核验"} · ${taxon}`;
  }).join("；");
}

function Rows({ rows, pending = false, emptyText }: { rows: TargetIdentityOverlap[]; pending?: boolean; emptyText?: string }) {
  if (!rows.length) return <p className="section-help">{emptyText ?? (pending ? "当前返回记录中没有可列出的共同名称候选。" : "当前返回、已完成编号核验的记录中未取得共同标准靶点。")}</p>;
  return <><div className="table-wrap"><table className="data-table"><thead><tr><th>{pending ? "人类参考候选" : "标准靶点"}</th><th>标准主键</th><th>中药侧来源记录</th><th>疾病侧来源记录</th></tr></thead><tbody>{rows.slice(0, 20).map(row => <tr key={row.key}><td>{row.label}</td><td>{row.key}</td><td>{records(row.herbRecords)}</td><td>{records(row.diseaseRecords)}</td></tr>)}</tbody></table></div>{rows.length > 20 && <p className="section-help">页面显示前20项；完整返回列表包含在JSON中。</p>}</>;
}

function GeneMappedProteinRows({ rows }: { rows: GeneMappedProteinOverlap[] }) {
  if (!rows.length) return <p className="section-help">当前共同基因中没有可唯一映射的人类 UniProt 蛋白。</p>;
  return <div className="table-wrap"><table className="data-table"><thead><tr><th>UniProt 蛋白</th><th>UniProt accession</th><th>对应共同基因</th><th>中药侧基因来源记录</th><th>疾病侧基因来源记录</th></tr></thead><tbody>{rows.slice(0, 20).map(row => <tr key={row.key}>
    <td>{row.label}</td><td>{row.accession}</td><td>{row.geneLabels.map((label, index) => `${label}（${row.geneKeys[index]}）`).join("；")}</td>
    <td>{records(row.herbGeneRecords)}</td><td>{records(row.diseaseGeneRecords)}</td>
  </tr>)}</tbody></table>{rows.length > 20 && <p className="section-help">页面显示前20项；完整列表可在靶点核验 JSON 中查看。</p>}</div>;
}

export function TargetIdentityResults({ result }: { result: NetworkPharmacologyResult }) {
  const identity = result.targetIdentity;
  if (!identity) return <p className="section-help">此历史任务没有标准靶点映射快照；重新检索可按当前版本核验。</p>;
  if (!identity.available || !identity.herb || !identity.disease) return <p className="notice-info">{identity.reason || "标准靶点映射暂不可用。"}</p>;
  const { herb, disease } = identity;
  const genes = identity.geneIntersections ?? [], proteins = identity.proteinIntersections ?? [];
  const geneMappedProteins = identity.geneMappedProteinIntersections ?? [];
  const geneProteinCrosswalk = identity.geneProteinCrosswalkSummary;
  const entityIdComparison = identity.entityIdComparison;
  const referenceCatalogNames = Object.keys(identity.referenceCatalogs ?? {}).map(key => ({
    uniprotReviewedHuman: "UniProt 人类人工审阅条目",
    ncbiGeneHuman: "NCBI Gene 人类基因符号、名称与别名",
  }[key] ?? key));
  const sourceSpeciesAssertions = Object.entries(identity.sourceSpeciesAssertions ?? {});
  const sourceLabels: Record<string, string> = {
    "disease-herb": "疾病—中药工作簿",
    "disease-targets": "疾病靶点工作簿",
  };
  const relationLabels: Record<string, string> = {
    disease_target: "疾病—靶点",
    disease_herb_target: "疾病—中药—靶点",
    disease_target_herb_context: "来源文件指向药材工作簿",
  };
  const herbCounts = sideCounts(herb), diseaseCounts = sideCounts(disease);
  const verifiedGeneOverlap = identity.verifiedGeneIntersectionCount ?? 0;
  const candidateGeneOverlap = identity.pendingGeneOverlapCount ?? 0;
  const diseaseEvidence = identity.diseaseTargetEvidence;
  const candidateIdentity = diseaseEvidence?.candidateIdentity;
  const candidateSideCounts = candidateIdentity?.candidateSide ? sideCounts(candidateIdentity.candidateSide) : null;
  const herbContextEntityCount = diseaseEvidence?.herbContextEntityCount ?? 0;
  const herbContextRelationCount = diseaseEvidence?.herbContextRelationCount ?? 0;
  const reviewedScope = diseaseEvidence?.scope === "reviewed_direct_disease_targets_v1";
  const directIdentityScope = diseaseEvidence?.scope === "direct_disease_target_identity_v2";
  const completeIdentityStats = directIdentityScope || identity.coverage?.scope === "all_active_relations_for_matched_entities" || (
    identity.coverage?.scope === "reviewed_direct_disease_targets_v1" && identity.coverage.rawRowLimitsApplied === false
  );
  const statusRows = [["中药侧", herbCounts], ["疾病侧", diseaseCounts]] as const;
  return <section className="figure-card target-identity-results" aria-label="标准靶点核验">
    <h3 className="section-title-sm">标准靶点核验</h3>
    <p className="section-help">基因交集按人类 NCBI Gene 编号计算。记录身份核验的 UniProt 交集只统计两侧靶点记录均核验到同一 accession 的情况；共享基因可唯一映射到的 UniProt accession 单独列出，不并入该交集，也不代表疾病来源直接记录了蛋白编号。疾病关联审阅状态单独统计。</p>
    {reviewedScope && (diseaseEvidence.candidateEntityCount > 0 || herbContextEntityCount > 0) ? <div className="notice-warning">
      <p>待审核的直接疾病关联：{diseaseEvidence.candidateEntityCount.toLocaleString()} 个靶点实体、{diseaseEvidence.candidateRelationCount.toLocaleString()} 条关系；药材上下文：{herbContextEntityCount.toLocaleString()} 个实体、{herbContextRelationCount.toLocaleString()} 条关系。它们不会计入确证疾病交集。</p>
      {candidateIdentity?.available && candidateSideCounts && <p>候选身份核验：{candidateSideCounts.verified.toLocaleString()} 个身份已确证，{candidateSideCounts.pending.toLocaleString()} 个身份待核验；与中药侧重叠 {candidateIdentity.verifiedGeneOverlapCount.toLocaleString()} 个标准基因、{candidateIdentity.verifiedProteinOverlapCount.toLocaleString()} 个 UniProt 主键，另有 {candidateIdentity.pendingGeneOverlapCount.toLocaleString()} 个基因候选重叠。身份映射只说明靶点是谁，不代表疾病关联已经核实。</p>}
      <details><summary>疾病相关来源与数量</summary><div className="table-wrap"><table className="data-table"><thead><tr><th>来源</th><th>关系类型</th><th>来源实体</th><th>关系记录</th><th>处理</th></tr></thead><tbody>{diseaseEvidence.candidateSources.map((source, index) => <tr key={`${source.sourceSlug}-${source.sourceVersion}-${source.relationType}-${index}`}><td>{sourceLabels[source.sourceSlug] ?? source.sourceSlug} · {source.sourceVersion}</td><td>{relationLabels[source.relationType] ?? source.relationType}</td><td>{source.entityCount.toLocaleString()}</td><td>{source.relationCount.toLocaleString()}</td><td>{source.scope === "analysis" ? "纳入分析" : source.scope === "context" ? "药材上下文，不计疾病靶点" : "疾病关联待审核"}</td></tr>)}</tbody></table></div><p className="section-help">原始来源行与关系仍保留在数据库及完整证据导出中。</p></details>
    </div> : !reviewedScope && !directIdentityScope ? <p className="notice-warning">这是按旧统计口径保存的分析快照，疾病侧可能混入未审核的汇总表或药材上下文关系。请重新提交分析后查看新口径结果。</p> : null}
    {reviewedScope && candidateIdentity?.available && (candidateIdentity.verifiedGeneOverlapCount > 0 || candidateIdentity.verifiedProteinOverlapCount > 0 || candidateIdentity.pendingGeneOverlapCount > 0) && <details className="raw-details">
      <summary>待审核疾病关联的身份重叠线索（不计入确证交集）</summary>
      <p className="section-help">以下重叠来自身份已确证或单一映射候选。疾病关联本身尚未审核，因此只作为检索线索，不计入上方确证交集。</p>
      {candidateIdentity.verifiedGeneOverlapCount > 0 && <><h4>标准基因重叠：{candidateIdentity.verifiedGeneOverlapCount.toLocaleString()}</h4><Rows rows={candidateIdentity.geneOverlaps} />{candidateIdentity.geneRowsTruncated && <p className="section-help">接口返回前100个标准基因。</p>}</>}
      {candidateIdentity.verifiedProteinOverlapCount > 0 && <><h4>来源直接 UniProt 编号重叠：{candidateIdentity.verifiedProteinOverlapCount.toLocaleString()}</h4><Rows rows={candidateIdentity.proteinOverlaps} />{candidateIdentity.proteinRowsTruncated && <p className="section-help">接口返回前100个 UniProt accession。</p>}</>}
      {candidateIdentity.pendingGeneOverlapCount > 0 && <><h4>待核验基因候选重叠：{candidateIdentity.pendingGeneOverlapCount.toLocaleString()}</h4><Rows rows={candidateIdentity.pendingGeneOverlaps} pending />{candidateIdentity.pendingGeneRowsTruncated && <p className="section-help">接口返回前100个待核验基因候选。</p>}</>}
    </details>}
    <div className={`np-metrics ${directIdentityScope ? "np-metrics-identities" : ""}`}>
      <div><span>{directIdentityScope ? "标准基因身份交集" : "已审核关联 · 标准基因交集"}</span><strong>{verifiedGeneOverlap.toLocaleString()}</strong></div>
      {!directIdentityScope && candidateIdentity?.available && <>
        <div><span>待审关联 · 标准基因重叠</span><strong>{candidateIdentity.verifiedGeneOverlapCount.toLocaleString()}</strong></div>
        <div><span>待审关联 · 两侧记录核验到相同 UniProt</span><strong>{candidateIdentity.verifiedProteinOverlapCount.toLocaleString()}</strong></div>
      </>}
      {directIdentityScope && <>
      <div><span>两侧记录核验到相同 UniProt 编号</span><strong>{(identity.verifiedProteinIntersectionCount ?? 0).toLocaleString()}</strong></div>
        <div><span>共同基因唯一映射的 UniProt 蛋白</span><strong>{(identity.geneMappedProteinIntersectionCount ?? 0).toLocaleString()}</strong></div>
      </>}
      <div><span>身份映射待核验的基因重叠</span><strong>{candidateGeneOverlap.toLocaleString()}</strong></div>
    </div>
    {directIdentityScope && geneProteinCrosswalk && <p className="section-help">GeneID 映射核对：{geneProteinCrosswalk.sharedGeneCount.toLocaleString()} 个共同基因中，{geneProteinCrosswalk.uniqueUniProtGeneCount.toLocaleString()} 个基因只对应一个人类 UniProt accession，{geneProteinCrosswalk.noUniProtMappingGeneCount.toLocaleString()} 个没有对应编号，{geneProteinCrosswalk.multipleUniProtMappingGeneCount.toLocaleString()} 个对应多个编号，未计入唯一映射蛋白。</p>}
    <div className="table-wrap"><table className="data-table"><thead><tr><th>集合</th><th>靶点实体（去重）</th><th>身份已确证</th><th>单一映射待核验</th><th>需补录或消歧</th><th>标准基因</th><th>标准蛋白</th></tr></thead><tbody>{[["中药侧", herb, herbCounts], [directIdentityScope ? "疾病侧（直接来源）" : "已审核疾病侧", disease, diseaseCounts]].map(([name, side, counts]) => {
      const s = side as typeof herb;
      const summary = counts as typeof herbCounts;
      return <tr key={name as string}><td>{name as string}</td><td>{summary.records.toLocaleString()}</td><td>{summary.verified.toLocaleString()}</td><td>{summary.candidate.toLocaleString()}</td><td>{summary.needsReview.toLocaleString()}</td><td>{s.genes.toLocaleString()}</td><td>{s.proteins.toLocaleString()}</td></tr>;
    })}{!directIdentityScope && candidateSideCounts && candidateIdentity?.candidateSide && <tr><td>待审核疾病候选侧</td><td>{candidateSideCounts.records.toLocaleString()}</td><td>{candidateSideCounts.verified.toLocaleString()}</td><td>{candidateSideCounts.candidate.toLocaleString()}</td><td>{candidateSideCounts.needsReview.toLocaleString()}</td><td>{candidateIdentity.candidateSide.genes.toLocaleString()}</td><td>{candidateIdentity.candidateSide.proteins.toLocaleString()}</td></tr>}</tbody></table></div>
    {directIdentityScope ? <p className="section-help">疾病集合使用直接来源关系，并排除药材工作簿上下文。标准编号与物种核验通过的记录参与身份交集；其中 {diseaseEvidence?.candidateEntityCount.toLocaleString()} 个来源实体的疾病关联尚待审核。</p> : <p className="section-help">“已审核疾病侧”只统计来源明确标记为关联已审阅的直接记录；候选数据放在单独一行。身份已确证表示基因或蛋白编号已对齐，不表示该靶点与疾病的关联已经审核。单一映射待核验表示当前只定位到一个参考条目，但证据不足以确证；需补录或消歧包括多重匹配、标识冲突和无匹配。</p>}
    {sourceSpeciesAssertions.length > 0 && <details className="raw-details"><summary>来源物种确认</summary><p className="section-help">{sourceSpeciesAssertions.map(([source, assertion]) => `${sourceLabels[source] ?? source}：${assertion.organism}（确认于 ${assertion.confirmedAt}）`).join("；")}。原始工作簿未带物种列，此处记录项目范围确认。</p></details>}
    {statusRows.some(([, counts]) => counts.pending > 0) && <details className="raw-details">
      <summary>身份解析明细</summary>
      <div className="table-wrap"><table className="data-table"><thead><tr><th>集合</th><th>单一映射待核验</th><th>多重匹配</th><th>标识冲突</th><th>无匹配</th></tr></thead><tbody>{statusRows.map(([name, counts]) => <tr key={name}><td>{name}</td>{["candidate", "ambiguous", "conflict", "unmapped"].map(status => <td key={status}>{(Object.fromEntries(counts.breakdown)[status] ?? 0).toLocaleString()}</td>)}</tr>)}</tbody></table></div>
      <p className="section-help">这些是来源靶点记录的身份状态数，不是基因交集数。物种范围已确认后，仍可能因编号缺失、冲突或名称无法唯一匹配而待核验。</p>
    </details>}
    {entityIdComparison && <details className="raw-details">
      <summary>原始实体 ID 明细（本库诊断：{entityIdComparison.intersectionCount.toLocaleString()}）</summary>
      <p className="section-help">内部实体 ID 是本项目数据库的记录编号，不是跨库标准靶点编号。此处比较当前分析集合中的原始实体记录；它不替代上方按标准编号计算的交集。跨库靶点比较请看上方标准基因与蛋白交集。</p>
      {entityIdComparison.intersectionEntities.length ? <div className="table-wrap"><table className="data-table"><thead><tr><th>实体 ID</th><th>名称</th><th>类型</th><th>稳定标识</th></tr></thead><tbody>{entityIdComparison.intersectionEntities.map(item => <tr key={item.id}><td>{item.id}</td><td>{item.label}</td><td>{item.entity_type}</td><td>{item.stable_id}</td></tr>)}</tbody></table></div> : <p className="section-help">完整有效关系集合中没有相同实体 ID。</p>}
      {entityIdComparison.rowsTruncated && <p className="section-help">交集实体超过100个，页面表格只显示前100项。</p>}
      <div className="download-panel"><button type="button" disabled={!entityIdComparison.intersectionEntities.length} onClick={() => downloadText("complete-entity-id-intersection.csv", encodeCsv(["entityId", "label", "entityType", "stableId"], entityIdComparison.intersectionEntities.map(item => [item.id, item.label, item.entity_type, item.stable_id])), "text/csv;charset=utf-8")}>导出完整关系集实体 ID 交集</button></div>
    </details>}
    {!entityIdComparison && <p className="notice-warning">该历史任务没有保存完整关系集的原始实体 ID 交集；图中的旧交集数只代表当时返回的结果子集。重新执行检索即可生成完整统计。</p>}
    {(herbCounts.summaryMismatch || diseaseCounts.summaryMismatch) && <p className="notice-warning">返回汇总与各核验状态数量不一致；页面已按状态明细合计显示，请核查此任务保存的映射版本。</p>}
    {(herbCounts.pending > 0 || diseaseCounts.pending > 0) && <p className="notice-warning">另有 {candidateGeneOverlap.toLocaleString()} 个可能重叠的基因候选尚未确证；它们不计入上方交集。其余未核验记录需要补充编号或消歧。</p>}
    {Boolean(herb.geneUnresolvedRecords || disease.geneUnresolvedRecords) && <p className="section-help">部分已核验蛋白没有唯一的基因对照，只计入蛋白层级。</p>}
    {completeIdentityStats ? <p className="section-help">靶点身份统计与标准交集覆盖匹配实体的全部有效关系；网络图、候选靶点和原始证据表仍受返回上限影响。</p> : Object.values(result.rawLimits?.inputRelationsTruncated ?? {}).some(Boolean) && <p className="section-help">本次标准化统计的来源关系读取存在上限；当前身份与交集只适用于本次返回子集。</p>}
    <details className="raw-details" open={genes.length > 0}><summary>已核验基因交集（{identity.verifiedGeneIntersectionCount ?? 0}）</summary><Rows rows={genes} /></details>
    <details className="raw-details"><summary>两侧记录核验到相同 UniProt 编号（{identity.verifiedProteinIntersectionCount ?? 0}）</summary><p className="section-help">仅列出两侧靶点记录均已核验到同一人类 UniProt accession 的条目。</p><Rows rows={proteins} emptyText="直接 UniProt accession 交集为 0；若共同基因可唯一映射到蛋白，请查看下方独立列出的交叉映射结果。" /></details>
    {directIdentityScope && <details className="raw-details" open={geneMappedProteins.length > 0}><summary>共享基因唯一映射的 UniProt accession（{identity.geneMappedProteinIntersectionCount ?? 0}）</summary><p className="section-help">通过两侧共同的标准 GeneID，在当前人类 UniProt 参考目录中仅保留一对一映射。表内展示的来源记录仍是基因记录；此结果是编号交叉映射，不是疾病来源直接蛋白证据，也不新增疾病关联证据。</p><GeneMappedProteinRows rows={geneMappedProteins} />{identity.geneMappedProteinRowsTruncated && <p className="section-help">仅展示前100个 accession；完整数量见上方统计。</p>}</details>}
    <details className="raw-details"><summary>尚未确证的候选基因重叠（{candidateGeneOverlap.toLocaleString()}）</summary><p className="section-help">这里列出两侧可能对应同一标准基因、但现有身份依据不足以纳入确证交集的记录。</p><Rows rows={identity.pendingCandidates ?? []} pending />{identity.pendingRowsTruncated && <p className="section-help">候选超过100项，接口已截断。</p>}</details>
    <div className="download-panel"><button type="button" disabled={!genes.length} onClick={() => downloadText("verified-gene-intersection.csv", encodeCsv(["standardKey", "label", "taxon", "herbRecords", "diseaseRecords", "referenceVersion"], genes.map(row => [row.key, row.label, row.taxon, records(row.herbRecords), records(row.diseaseRecords), identity.referenceVersion ?? ""])), "text/csv;charset=utf-8")}>导出已核验基因交集</button><button type="button" onClick={() => downloadText("target-identity-audit.json", JSON.stringify(identity, null, 2), "application/json;charset=utf-8")}>导出靶点核验记录</button></div>
    <details className="raw-details"><summary>映射版本与追溯</summary><p className="section-help">参考目录：{referenceCatalogNames.length ? referenceCatalogNames.join("；") : "当前版本未记录目录详情"}。新版本优先采用 NCBI Gene 标准符号与全名，再匹配别名；同名冲突保留多候选。来源物种缺失时，仍保留未知物种。映射版本：{identity.referenceVersion}；比较规则：{identity.comparisonVersion ?? "历史规则"}；校验和：{identity.referenceSha256}。原始实体编号、关系及历史任务保持可追溯。</p></details>
  </section>;
}
