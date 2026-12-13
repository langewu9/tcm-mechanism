import type { CSSProperties } from "react";
import { decorateReferenceExcerpt } from "./caseEvidenceHighlights";
import type { ReferenceCase } from "../api/caseCorpus";
import "../styles/case-library.css";

export function CaseCorpusEvidenceDetail({ record, excerptFirst = false, highlightQuote, showColors }: {
  record: ReferenceCase; excerptFirst?: boolean; highlightQuote?: string; showColors?: boolean;
}) {
  const text = record.originalExcerpt;
  const { segments, legend } = decorateReferenceExcerpt(text || "", record.clinicalFeatures, { showColors, quote: highlightQuote });
  const excerpt = text ? <div className="case-reference-excerpt">
    <h4 className="section-title-sm">原案摘录</h4>
    {showColors && (legend.length ? <ul className="assistant-entity-legend" aria-label="已标出的原案字段">
      {legend.map(kind => <li key={kind.label} className="assistant-entity-color" style={{ "--case-kind": kind.color } as CSSProperties}>{kind.label}</li>)}
    </ul> : <p className="section-help">这段摘录没有可以和原文逐字核对的分类字段。</p>)}
    <p className="case-reference-text">{segments.map(part => {
      const style = part.category ? { "--case-kind": part.category.color } as CSSProperties : undefined;
      if (part.quoted) return <mark key={part.start}
        className={part.category ? "assistant-review-mark assistant-entity-color" : "assistant-review-mark"}
        style={style} title={part.category?.label}>{part.text}</mark>;
      if (part.category) return <span key={part.start} className="assistant-entity-color"
        style={style} title={part.category.label}>{part.text}</span>;
      return part.text;
    })}</p>
  </div> : excerptFirst ? <p className="section-help">这条证据未保存原案摘录，以下为本次保存的字段和出处。</p> : null;

  return <>
    <p className="section-help">{record.recordStatus || "未标注人工核校状态"}</p>
    {excerptFirst && excerpt}
    <dl className="case-reference-fields">{Object.entries(record.clinicalFeatures ?? {}).map(([field, value]) => <div key={field} className={value.length > 100 ? "case-reference-wide" : undefined}><dt>{field}</dt><dd>{value}</dd></div>)}</dl>
    {!excerptFirst && excerpt}
    <dl className="case-reference-fields"><div><dt>出处</dt><dd>{record.source || "原表未提供出处"}</dd></div><div><dt>来源医生</dt><dd>{record.sourceDoctor || "未登记"}</dd></div>
      <div><dt>原表编号</dt><dd>{record.caseId}</dd></div><div><dt>工作表</dt><dd>{record.sourceSheet}</dd></div>
      <div><dt>版本</dt><dd>{record.sourceVersion}</dd></div>{record.sourceLink && <div><dt>文献标识 / 链接</dt><dd>{record.sourceLink}</dd></div>}</dl>
  </>;
}

export function CaseCorpusEvidence({ records, citations = [], sourcePrefix }: { records: ReferenceCase[]; citations?: string[]; sourcePrefix?: string }) {
  return <div className="case-corpus-evidence">{records.map(record => <details className="case-reference-evidence" key={record.refId} id={sourcePrefix && sourcePrefix + record.id}>
    <summary>{citations.includes(record.refId) && <span className="status-badge assistant-cited">已引用</span>}{record.title}</summary>
    <CaseCorpusEvidenceDetail record={record} />
  </details>)}</div>;
}
