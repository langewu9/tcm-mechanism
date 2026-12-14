import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Bot, CircleHelp, LoaderCircle, Search, X } from "lucide-react";
import { ApiError } from "../api/client";
import { createResearchAssistantTask, getAssistantCasePage, type SymptomPolarity } from "../api/assistant";
import { getAnalysisTask, type AnalysisTask } from "../api/datasets";
import { restoreLatestAssistantTask } from "../api/task-restoration";
import { searchCatalogEntities, type KnowledgeEntity, type KnowledgeSearchPage } from "../api/catalog";
import { getCaseCorpusSummary, type CaseCorpusSummary, type ReferenceCase } from "../api/caseCorpus";
import { CaseCorpusEvidenceDetail } from "../components/CaseCorpusEvidence";

const entityTypes = [
  ["", "全部实体"], ["disease", "疾病"], ["herb", "中药"], ["formula", "方剂"],
  ["compound", "成分"], ["syndrome", "证候"], ["gene", "基因"], ["protein", "蛋白"], ["pathway", "通路"],
];
const entityLabels = Object.fromEntries(entityTypes.filter(([value]) => value).map(([value, label]) => [value, label]));
const taskStatusLabels: Record<AnalysisTask["status"], string> = { queued: "排队中", running: "运行中", succeeded: "已完成", failed: "失败", cancelled: "已取消" };

const rewriteLabels = {
  applied: "已用本机仲景补充检索。",
  unavailable: "口语理解暂不可用，已按原问题检索。",
  not_needed: "无需转换，已按原问题检索。",
  no_terms: "未提取到合适的检索词，已按原问题检索。",
  no_matches: "转换后的检索词未命中，已按原问题检索。",
};

const vectorLabels = {
  applied: "本次已用本机 DeepPulse-M3 辅助检索。候选已合并去重，不代表已通过同诊次核验。",
  unavailable: "向量补检不可用，已保留原检索结果。",
  not_needed: "本次无需向量补检，按原检索规则处理。",
};

type AssistantResult = {
  analysisKind?: string;
  source?: string;
  answer?: string;
  answerMode?: "verbatim";
  answerOrigin?: "direct" | "model" | "verified";
  verificationReason?: "model_abstained" | "separate_passages" | "local_only" | "same_sentence";
  quoteReferences?: string[];
  citations?: string[];
  uncertainties?: string[];
  model?: { name: string; version: string } | null;
  evidence?: {
    entities: Array<{ refId: string; entityType: string; label: string; stableId: string; source: string | null; sourceVersion: string | null }>;
    relations: Array<{ refId: string; subject: string; predicate: string; object: string; evidenceType: string; evidenceText: string; source: string; sourceVersion: string; sourceRecordId: string }>;
    cases?: ReferenceCase[];
    caseCorpus?: CaseCorpusSummary & {
      matchedCount: number;
      browsableCount?: number;
      matchPolicy?: {
        version: 1;
        mode: "same_visit" | "polarity_visit" | "keyword" | "needs_clarification";
        requiredTerms: string[];
        sameSentence?: boolean;
        clarificationReason?: "unsupported_medication_filter" | "conditional_query";
        clarification?: { version: 1; term: string; positiveTerms: string[]; categories: string[] };
        polarity?: SymptomPolarity;
        categories?: string[];
        candidateCount: number;
        excludedSelectedCount: number;
      };
      truncated: boolean;
      queryRewrite?: { status: keyof typeof rewriteLabels; terms?: string[] };
      vectorRetrieval?: { status: keyof typeof vectorLabels; addedCount?: number; partial?: boolean };
      conditionRetrieval?: { version: number; category?: string };
    };
    truncated: boolean;
  };
};

function referenceKey(record: ReferenceCase) {
  return record.refId || "legacy:" + record.id;
}

const REVIEW_SOURCE_ID = "assistant-review-source";
const CASE_PAGE_SIZE = 4;
type CaseBrowseState = {
  taskId: number;
  page: number;
  count?: number;
  results?: ReferenceCase[];
  loading?: number;
  failure?: { target: number; message: string };
  notice?: string;
};

function errorMessage(error: unknown) {
  return error instanceof ApiError ? error.message : "请求未完成，请稍后重试。";
}

export function ResearchAssistantPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const activeEntry = useRef(location.key);
  useEffect(() => { activeEntry.current = location.key; }, [location.key]);
  const [search, setSearch] = useState("");
  const [searchType, setSearchType] = useState("");
  const [results, setResults] = useState<KnowledgeSearchPage | null>(null);
  const [selected, setSelected] = useState<KnowledgeEntity[]>([]);
  const [question, setQuestion] = useState("");
  const [allowModel, setAllowModel] = useState(false);
  const [allowRewrite, setAllowRewrite] = useState(false);
  const [allowVector, setAllowVector] = useState(false);
  const [task, setTask] = useState<AnalysisTask | null>(null);
  const [dismissedClarification, setDismissedClarification] = useState<number | null>(null);
  const [referenceSelection, setReferenceSelection] = useState<{
    taskId: number; key: string; quote?: string; focus: boolean;
  } | null>(null);
  const [caseBrowse, setCaseBrowse] = useState<CaseBrowseState | null>(null);
  const pageRequest = useRef<{ taskId: number; controller: AbortController } | null>(null);
  function cancelPageRequest() {
    pageRequest.current?.controller.abort();
    pageRequest.current = null;
  }
  useEffect(() => {
    // The new page controls may be clickable before the old effect cleans up.
    // Only abort the request owned by the task that is leaving.
    const owner = task?.id;
    return () => {
      if (owner !== undefined && pageRequest.current?.taskId === owner) cancelPageRequest();
    };
  }, [task?.id]);

  const [showSourceColors, setShowSourceColors] = useState(false);
  const referenceHeading = useRef<HTMLHeadingElement>(null);
  const answerHeading = useRef<HTMLHeadingElement>(null);
  const [pending, setPending] = useState<"catalog" | "question" | null>(null);
  const busy = pending !== null;
  const [searchError, setSearchError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [corpus, setCorpus] = useState<CaseCorpusSummary | null>(null);
  const [requestedCategory, setCaseCategory] = useState("");
  const caseCategory = corpus?.categories?.find(item => item.key === requestedCategory)?.key ?? "";
  const draftEdited = useRef(false);
  const [referenceCases, setReferenceCases] = useState<Array<{ id: number; title: string }>>([]);
  const mounted = useRef(true);
  const submitting = useRef(false);
  const searchSequence = useRef(0);

  useEffect(() => {
    mounted.current = true;
    getCaseCorpusSummary().then(data => { if (mounted.current) setCorpus(data); }).catch(() => {});
    return () => { mounted.current = false; searchSequence.current += 1; };
  }, []);
  const [restoring, setRestoring] = useState(true);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoreAttempt, setRestoreAttempt] = useState(0);
  const [pollError, setPollError] = useState<string | null>(null);
  const [pollAttempt, setPollAttempt] = useState(0);
  const taskGeneration = useRef(0);
  const canConsent = !restoring && pending !== "question";
  const canUseModel = canConsent && Boolean(corpus?.modelConfiguration?.configured);
  const rewriteAvailable = corpus?.queryRewriteAvailable === true;
  const canRewrite = canConsent && rewriteAvailable;
  const vectorAvailable = corpus?.vectorRetrievalAvailable === true;
  const canUseVector = canConsent && vectorAvailable;

  function clearConsent() {
    setAllowModel(false);
    setAllowRewrite(false);
    setAllowVector(false);
  }

  useEffect(() => {
    let active = true;
    const generation = taskGeneration.current;
    setRestoring(true); setRestoreError(null); clearConsent();
    void restoreLatestAssistantTask().then((saved) => {
      if (!active || generation !== taskGeneration.current || !saved) return;
      setTask(saved);
      // Restoration never restores model consent or resubmits a saved question.
      const question = saved.input_parameters.question;
      if (!draftEdited.current && typeof question === "string") {
        setQuestion(question.slice(0, 2000));
        const scope = saved.input_parameters.caseCategory;
        if (typeof scope === "string") setCaseCategory(scope);
      }
    }).catch((cause: unknown) => {
      if (active && generation === taskGeneration.current) setRestoreError(errorMessage(cause));
    }).finally(() => { if (active) setRestoring(false); });
    return () => { active = false; };
  }, [restoreAttempt]);

  useEffect(() => {
    const draft = (location.state as { draftQuestion?: unknown } | null)?.draftQuestion;
    if (typeof draft === "string") setQuestion(draft.slice(0, 2000));
    const references = (location.state as { referenceCases?: unknown } | null)?.referenceCases;
    if (typeof draft === "string" || (Array.isArray(references) && references.length)) {
      draftEdited.current = true;
      setCaseCategory("");
    }
    // Consuming an incoming draft must not clear the current form's selected cases.
    if (typeof draft === "string" || Array.isArray(references)) {
      setReferenceCases(Array.isArray(references) ? references.filter((item): item is { id: number; title: string } =>
        item && typeof item === "object" && Number.isSafeInteger(item.id) && item.id > 0 && typeof item.title === "string").slice(0, 4) : []);
    }
    clearConsent();
  }, [location.key, location.state]);

  useEffect(() => {
    if (!task || !["queued", "running"].includes(task.status)) return;
    let active = true;
    const generation = taskGeneration.current;
    const timer = window.setTimeout(() => {
      void getAnalysisTask(task.id).then((updated) => {
        if (!active || generation !== taskGeneration.current) return;
        if (updated.id !== task.id || updated.task_type !== "research_assistant") throw new Error("任务身份不一致。");
        setTask(updated); setPollError(null);
      }).catch((cause: unknown) => {
        if (active && generation === taskGeneration.current) setPollError(errorMessage(cause));
      });
    }, 1500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [task, pollAttempt]);

  function resetSearch() {
    searchSequence.current += 1;
    setResults(null);
    setSearchError(null);
    if (pending === "catalog") setPending(null);
  }

  async function searchKnowledge(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!search.trim() || busy || submitting.current) return;
    const sequence = ++searchSequence.current;
    setSearchError(null);
    setResults(null);
    setPending("catalog");
    try {
      const data = await searchCatalogEntities(search.trim(), searchType);
      if (mounted.current && sequence === searchSequence.current) setResults(data);
    } catch (cause) {
      if (mounted.current && sequence === searchSequence.current) setSearchError(errorMessage(cause));
    } finally {
      if (mounted.current && sequence === searchSequence.current) setPending(null);
    }
  }

  function fillExample() {
    draftEdited.current = true;
    setCaseCategory("fibrosis_test");
    setQuestion("肺纤维化医案中，同一诊次同时出现“干咳”和“气短”的记录有哪些？请摘录一条原文依据。");
    clearConsent();
  }

  function addEntity(entity: KnowledgeEntity) {
    clearConsent();
    setSelected((items) => items.some((item) => item.id === entity.id) || items.length >= 8 ? items : [...items, entity]);
  }

  async function submitQuestion(event?: FormEvent<HTMLFormElement>, choice?: SymptomPolarity) {
    event?.preventDefault();
    if (!question.trim() || submitting.current || busy || restoring) return;
    if (choice && (!task || !clarification || !canConfirmCurrentDraft)) return;
    const confirmationTaskId = choice ? task?.id : undefined;
    submitting.current = true;
    taskGeneration.current += 1;
    setRestoreError(null); setPollError(null);
    searchSequence.current += 1;
    setError(null);
    cancelPageRequest();
    setCaseBrowse(null);
    if (!choice) setTask(null);
    setReferenceSelection(null);
    setPending("question");
    // Consent covers this attempt only, including when the request fails.
    const useModel = !choice && allowModel && canUseModel;
    const rewriteQuery = !choice && allowRewrite && canRewrite;
    const useVector = !choice && allowVector && canUseVector;
    clearConsent();
    try {
      const created = await createResearchAssistantTask({
        question: question.trim(),
        entityIds: selected.map((entity) => entity.id),
        useModel,
        confirmModelSharing: useModel,
        ...(rewriteAvailable ? { rewriteQuery } : {}),
        ...(vectorAvailable ? { useVector } : {}),
        caseIds: referenceCases.map(record => record.id),
        caseCategory,
        ...(choice && confirmationTaskId ? { confirmationTaskId, confirmationChoice: choice } : {}),
      });
      if (!mounted.current) return;
      setTask(created);
      // An incoming draft is a one-time prefill. On reload the saved task takes priority.
      const state = location.state;
      if (activeEntry.current === location.key && state && typeof state === "object"
          && ("draftQuestion" in state || "referenceCases" in state)) {
        const rest = { ...state };
        delete rest.draftQuestion;
        delete rest.referenceCases;
        const params = new URLSearchParams(location.search);
        params.set("assistantView", "research");
        void navigate({ pathname: location.pathname, search: params.toString(), hash: location.hash },
          { replace: true, state: rest, preventScrollReset: true });
      }
    } catch (cause) { if (mounted.current) setError(errorMessage(cause)); }
    finally { submitting.current = false; if (mounted.current) setPending(null); }
  }

  const result = task?.status === "succeeded" ? task.result as AssistantResult : null;
  const direct = result?.answerOrigin === "direct";
  const verified = result?.answerOrigin === "verified";
  const rewrite = result?.evidence?.caseCorpus?.queryRewrite;
  const citedEvidence = new Set(result?.citations ?? []);
  // The answer references the original four (or fewer) records only. Extra
  // pages are transient, read-only views and never replace the task snapshot.
  const snapshotCases = result?.evidence?.cases ?? [];
  const caseCorpus = result?.evidence?.caseCorpus;
  const vector = caseCorpus?.vectorRetrieval;
  // Never infer strict matching from the wording of a restored question.
  const policy = caseCorpus?.matchPolicy?.version === 1 ? caseCorpus.matchPolicy : undefined;
  const sameVisit = (policy?.mode === "same_visit" || policy?.mode === "polarity_visit") && Array.isArray(policy.requiredTerms)
    && policy.requiredTerms.length > 0 && policy.requiredTerms.every(term => typeof term === "string" && term.trim())
    ? policy : undefined;
  const needsClarification = policy?.mode === "needs_clarification";
  const polarityVisit = sameVisit?.mode === "polarity_visit" ? sameVisit : undefined;
  const clarification = needsClarification && policy?.clarification?.version === 1
    && typeof policy.clarification.term === "string" && policy.clarification.term
    && Array.isArray(policy.clarification.positiveTerms) && Array.isArray(policy.clarification.categories)
    ? policy.clarification : undefined;
  const saved = task?.input_parameters;
  const sameIds = (value: unknown, current: number[]) =>
    Array.isArray(value) && value.length === current.length && value.every((id, i) => id === current[i]);
  const canConfirmCurrentDraft = task?.status === "succeeded" && question.trim() === saved?.question
    && caseCategory === (saved?.caseCategory ?? "") && sameIds(saved?.entityIds, selected.map(row => row.id))
    && sameIds(saved?.caseIds, referenceCases.map(row => row.id)) && dismissedClarification !== task?.id;
  const clarificationScope = caseCorpus?.categories?.filter(item => clarification?.categories.includes(item.key))
    .map(item => item.label).join("、");
  const searchedCategories = caseCorpus?.categories?.filter(item => sameVisit?.categories?.includes(item.key))
    .map(item => item.label).join("、");
  const browse = caseBrowse?.taskId === task?.id ? caseBrowse : null;
  const page = browse?.page ?? 1;
  const pageFailure = browse?.failure;
  const count = browse?.count ?? caseCorpus?.browsableCount;
  const pageCount = count !== undefined && Number.isSafeInteger(count) && count >= snapshotCases.length
    ? Math.ceil(count / CASE_PAGE_SIZE) : undefined;
  // Older tasks have only matchedCount, which excludes some manually chosen
  // cases. Use their truncation flag until the first successful page request.
  const canAdvance = pageCount === undefined ? !browse?.notice && caseCorpus?.truncated === true : page < pageCount;
  const showPager = snapshotCases.length > 0 && (page > 1 || canAdvance);
  const caseRecords = browse?.results ?? snapshotCases;
  const selection = referenceSelection?.taskId === task?.id ? referenceSelection : null;
  const firstRef = result?.answerMode === "verbatim" ? result.quoteReferences?.[0] : undefined;
  const noQuote = result?.answerMode === "verbatim" && !direct && result.quoteReferences?.length === 0;
  const answerTitle = verified ? (sameVisit?.sameSentence ? "同句原文 · 程序核验" : "同诊原文 · 程序核验")
    : noQuote ? "仲景 1.5B · 未选出引文"
    : direct ? "原案直接摘录"
    : result?.answerMode === "verbatim" ? "仲景 1.5B · 证据摘录" : "模型回答";
  const activeRecord = caseRecords.find(record => selection?.key === referenceKey(record))
    ?? (page === 1 && firstRef ? snapshotCases.find(record => record.refId === firstRef) : undefined)
    ?? (page === 1 ? snapshotCases.find(record => citedEvidence.has(record.refId)) : undefined)
    ?? caseRecords[0];
  const selectedQuote = activeRecord && selection?.key === referenceKey(activeRecord) ? selection?.quote : undefined;

  // One original passage may support several terms. Only display saved,
  // verbatim evidence for the currently selected visit, never a reconstruction.
  const matchQuotes = new Map<string, string[]>();
  if (sameVisit && Array.isArray(activeRecord?.matchEvidence)) {
    for (const item of activeRecord.matchEvidence) {
      if (!sameVisit.requiredTerms.includes(item?.term) || typeof item.quote !== "string" || !item.quote.trim()) continue;
      const terms = matchQuotes.get(item.quote) ?? [];
      const label = polarityVisit && item.polarity === "absent" ? "明确没有" + item.term : item.term;
      if (!terms.includes(label)) matchQuotes.set(item.quote, [...terms, label]);
    }
  }

  function showSnapshot() {
    cancelPageRequest();
    setCaseBrowse(task ? { taskId: task.id, page: 1, count } : null);
    setReferenceSelection(null);
  }

  const firstChoice = useRef<HTMLButtonElement>(null);
  const retryChoice = useRef<HTMLButtonElement>(null);
  const focusPage = useRef(false);
  useEffect(() => {
    if (!focusPage.current || browse?.loading) return;
    focusPage.current = false;
    if (browse && !selection?.focus) (pageFailure ? retryChoice : firstChoice).current?.focus();
  }, [browse, pageFailure, selection]);

  async function loadCasePage(target: number) {
    if (!task || !result || pageRequest.current?.taskId === task.id || target < 1 || target === page) return;
    focusPage.current = true;
    if (target === 1) { showSnapshot(); return; }
    if (pageRequest.current) cancelPageRequest();
    const previous = { taskId: task.id, page, count, results: browse?.results };
    const request = new AbortController();
    pageRequest.current = { taskId: task.id, controller: request };
    setReferenceSelection(current => current && { ...current, focus: false });
    setCaseBrowse({ ...previous, loading: target });
    try {
      const data = await getAssistantCasePage(task.id, target, request.signal);
      if (request.signal.aborted || !mounted.current) return;
      if (data.page !== target || data.pageSize !== CASE_PAGE_SIZE || !Number.isSafeInteger(data.count)
          || data.count < 0 || !Array.isArray(data.results) || data.results.length > CASE_PAGE_SIZE
          || data.results.some(record => !record || !Number.isSafeInteger(record.id) || typeof record.title !== "string")) {
        throw new Error("Invalid case page");
      }
      setReferenceSelection(null);
      if (!data.results.length) {
        setCaseBrowse({ taskId: task.id, page: 1, count: data.count, notice: "该页没有更多医案，已返回第 1 页。" });
      } else {
        setCaseBrowse({ taskId: task.id, page: target, count: data.count, results: data.results });
      }
    } catch (cause) {
      if (request.signal.aborted || !mounted.current) return;
      const message = cause instanceof ApiError && cause.status === 409
        ? "医案库版本已变化。请刷新页面或重新检索，原回答和引用仍保留在第 1 页。"
        : cause instanceof ApiError && cause.status === 404
          ? "任务不存在或当前账号无法访问。请刷新页面后重试。"
          : "暂时无法读取医案，请稍后重试。";
      setCaseBrowse({ ...previous, failure: { target, message } });
    } finally {
      if (pageRequest.current?.controller === request) pageRequest.current = null;
    }
  }

  useEffect(() => {
    if (selection?.focus && referenceHeading.current) {
      const heading = referenceHeading.current;
      // Finish scrolling before measuring. A smooth scroll would still report the previous position.
      heading.scrollIntoView({ block: "start", behavior: "instant" });
      const marks = heading.parentElement?.querySelectorAll<HTMLElement>("mark.assistant-review-mark");
      const first = marks?.[0];
      // Category colours can split a quote into several marks. Reveal both ends if they fit.
      marks?.[marks.length - 1]?.scrollIntoView({ block: "nearest", behavior: "instant" });
      if (first && heading.getBoundingClientRect().top < 96) {
        first.scrollIntoView({ block: "nearest", behavior: "instant" });
        first.tabIndex = -1;
        first.focus({ preventScroll: true });
      } else {
        heading.focus({ preventScroll: true });
      }
    }
  }, [selection]);

  function chooseReference(record: ReferenceCase, options?: { citation?: true; quote?: string }) {
    if (!task) return;
    if (options?.citation) showSnapshot();
    setReferenceSelection({ taskId: task.id, key: referenceKey(record), quote: options?.quote, focus: true });
  }

  function returnToAnswer() {
    answerHeading.current?.focus({ preventScroll: true });
    answerHeading.current?.scrollIntoView({ block: "start" });
  }
  const allEvidence = [
    ...(result?.evidence?.entities ?? []).map((item) => ({ refId: item.refId, title: `${item.label} · ${item.stableId}`, detail: `${item.source ?? "来源未登记"} ${item.sourceVersion ?? ""}` })),
    ...(result?.evidence?.relations ?? []).map((item) => ({ refId: item.refId, title: `${item.subject} → ${item.object} · ${item.predicate}`, detail: `${item.source} ${item.sourceVersion} / ${item.sourceRecordId}${item.evidenceText ? ` · ${item.evidenceText}` : ""}` })),
  ];

  return <>

      <div className="page-heading"><div className="page-heading-copy"><h1 className="page-title">远志助手 · 正式检索</h1><p className="page-description">检索本地参考医案，核对每条回答的出处。</p></div><div className="workspace-actions"><Link to="/assistant" className="btn btn-secondary">返回助手演示</Link><Link to="/research" className="btn btn-secondary"><Search size={16} />浏览知识目录</Link></div></div>
      {restoring && <p className="notice-info workspace-notice" role="status">正在读取最近的助手任务…</p>}
      {restoreError && <div className="notice-error workspace-notice" role="alert"><p>最近任务读取失败：{restoreError}</p><button className="btn btn-secondary" type="button" disabled={restoring || busy} onClick={() => setRestoreAttempt((value) => value + 1)}>重新读取历史任务</button></div>}
      <div className={"case-workspace-grid workspace-split assistant-research" + (activeRecord ? " assistant-research--compare" : "")}>
        <section className="workspace-split-stack">
          <form className="panel case-form" onSubmit={(event) => void submitQuestion(event)}>
            <div className="panel-header"><div><h2 className="section-title-sm">提出研究问题</h2><p className="section-help">参考医案按诊次检索，结果保存到当前账号。</p></div><span className="page-heading-icon"><Bot size={19} /></span></div>
            {referenceCases.length > 0 && <div className="assistant-reference-selection"><strong>已选参考医案</strong>{referenceCases.map(record => <p key={record.id}>{record.title}</p>)}<button type="button" className="btn btn-secondary" onClick={() => { setReferenceCases([]); clearConsent(); }}>清除选择</button></div>}
            <div className="case-form-fields"><label className="form-label">医案范围<select className="field" value={caseCategory} onChange={event => { draftEdited.current = true; setCaseCategory(event.target.value); clearConsent(); }}><option value="">按问题自动匹配</option>
              {corpus?.categories?.map(({ key, label, count }) => <option key={key} value={key}>{label}（{count}）</option>)}</select></label>
            <div className="assistant-prompt-label"><label className="form-label" htmlFor="assistant-question">问题</label>
              {corpus?.categories?.some(item => item.key === "fibrosis_test" && item.count) &&
                <button type="button" onClick={fillExample} disabled={busy || restoring}>填入肺纤维化示例</button>}
            </div>
            <textarea className="field case-textarea" id="assistant-question" maxLength={2000} value={question} onChange={(event) => { draftEdited.current = true; setQuestion(event.target.value); clearConsent(); }} placeholder="可用引号指定关键词，例如“干咳”和“气短”。" required />
            <p className="section-help">{corpus?.available ? `参考医案 ${corpus.recordCount.toLocaleString("zh-CN")} 条 · 关键词检索` : "参考医案库连接待核验"}{corpus?.modelConfiguration?.configured ? ` · ${corpus.modelConfiguration.name}` : " · 证据整理模型未配置，可正常检索原案"}</p>
            <div className="assistant-search-options">
              {rewriteAvailable && <label className="proteomics-consent">
                <input type="checkbox" name="rewriteQuery" checked={allowRewrite} disabled={!canRewrite} onChange={(event) => setAllowRewrite(canRewrite && event.target.checked)} />
                <span><strong>用本机仲景理解口语问题</strong>
                  <small>这一步只发送本次问题，不发送医案或目录记录。仅用于肺纤维化；精确词、指定诊次和否定条件仍按原问题检索。</small>
                </span>
              </label>}
              {corpus?.vectorRetrievalAvailable !== undefined && <label className="proteomics-consent">
                <input type="checkbox" name="useVector" checked={allowVector} disabled={!canUseVector} onChange={(event) => setAllowVector(canUseVector && event.target.checked)} />
                <span><strong>试用向量补检</strong>
                  <small>{vectorAvailable
                    ? "仅本次将问题和检索参数交给本机 DeepPulse-M3 补充候选，不发送医案。同诊次查询不补检，只按原文核验。"
                    : "本机 DeepPulse-M3 暂不可用，仍可按原方式检索。"}</small>
                </span>
              </label>}
              <label className="proteomics-consent">
                <input type="checkbox" name="useModel" checked={allowModel} disabled={!canUseModel} onChange={(event) => setAllowModel(canUseModel && event.target.checked)} />
                <span><strong>{corpus?.modelConfiguration?.name === "ZhongJing-3-1.5B-V2" ? "本次使用仲景 1.5B 摘录证据" : "使用本机 / 内网模型整理本次证据"}</strong>
                  <small>仅向配置的模型发送本次问题、所选目录记录和参考医案片段。仅供科研核对。</small>
                </span>
              </label>
            </div></div>
            {error && <div className="notice-error" role="alert">{error}</div>}
            <div className="case-form-footer">
              <p>{allowModel ? "请核对摘录与原案。" : allowVector || allowRewrite ? "仅辅助检索，不用模型整理医案。" : "未勾选时仅检索原文。"}</p>
              {activeRecord && <button type="button" className="btn btn-secondary" onClick={returnToAnswer}>查看本次对照</button>}
              <button className="btn btn-primary" type="submit" disabled={busy || restoring || !question.trim()}>
                {pending === "question" ? <><LoaderCircle size={15} className="spin" />正在提交…</> : <><Bot size={15} />{allowModel ? "检索并分析" : "检索证据"}</>}
              </button>
            </div>
          </form>
          <details className="panel assistant-catalog">
            <summary><Search size={16} />补充知识目录（可选）<span>已选 {selected.length} / 8</span></summary>
            <form className="case-form-fields" onSubmit={(event) => void searchKnowledge(event)}>
              <label className="form-label">名称<input className="field" value={search} onChange={(event) => { setSearch(event.target.value); resetSearch(); }} placeholder="例如：黄芪、肺纤维化、槲皮素" required /></label>
              <label className="form-label">实体类型<select className="field" value={searchType} onChange={(event) => { setSearchType(event.target.value); resetSearch(); }}>{entityTypes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
              <button className="btn btn-secondary" type="submit" disabled={busy || !search.trim()}>
                {pending === "catalog" ? <><LoaderCircle size={15} className="spin" />正在搜索…</> : <><Search size={15} />搜索本地目录</>}
              </button>
              {searchError && <div className="notice-error" role="alert">{searchError}</div>}
            </form>
            {results && <div className="knowledge-entity-list assistant-entity-results">{results.results.map((entity) => {
              const hasVersionedSource = Boolean(entity.source_slug && entity.source_version);
              return <button className="knowledge-entity-option" key={entity.id} type="button" disabled={!hasVersionedSource || selected.some((item) => item.id === entity.id) || selected.length >= 8} onClick={() => addEntity(entity)}><span><strong>{entity.label}</strong><small>{entityLabels[entity.entity_type] ?? entity.entity_type} · {entity.stable_id}</small></span><small>{hasVersionedSource ? `${entity.source_slug} ${entity.source_version}` : "来源版本未登记，不能用于助手"}</small></button>;
            })}{!results.results.length && <p className="section-help">没有匹配的启用目录记录。</p>}</div>}
            <div className="case-list-items assistant-selected-list"><h3 className="section-title-sm">已选择 {selected.length}/8</h3>{selected.length ? selected.map((entity) => <div className="panel assistant-selected-item" key={entity.id}><span><strong>{entity.label}</strong><small>{entity.source_slug ?? "来源未登记"} {entity.source_version ?? ""}</small></span><button className="btn btn-secondary" type="button" aria-label={`移除${entity.label}`} onClick={() => { setSelected((items) => items.filter((item) => item.id !== entity.id)); clearConsent(); }}><X size={15} /></button></div>) : <p className="section-help">无需选择实体也能直接检索医案库。</p>}</div>
          </details>
        </section>
        <section className="case-list" aria-label="检索结果">
          {pending === "question" && <div className="panel empty-state" role="status"><LoaderCircle size={25} className="spin" /><strong>正在提交问题…</strong></div>}
          {!task && !restoring && pending !== "question" && <div className="panel empty-state"><CircleHelp size={25} /><strong>等待问题</strong><p>提交后在这里查看证据和最近一次任务结果。</p></div>}
          {task && <section className="panel assistant-task-result">
            <div className="case-list-heading" role="status"><div><p className="section-help">任务 #{task.id}</p><h2 className="section-title-sm">{task.status === "queued" || task.status === "running" ? "正在整理证据" : needsClarification ? "待确认条件" : task.status === "succeeded" ? "证据与回答" : "任务未完成"}</h2></div><span className={`status-badge ${needsClarification || task.status === "failed" ? "status-warning" : task.status === "succeeded" ? "status-success" : ""}`}>{needsClarification ? "待确认" : taskStatusLabels[task.status]}{["queued", "running"].includes(task.status) ? ` · ${task.progress}%` : ""}</span></div>
            {task.status === "failed" && <div className="notice-error" role="alert">{task.error_summary}</div>}
            {pollError && <div className="notice-error" role="alert"><p>暂时无法读取任务进度：{pollError} 任务未重新提交。</p><button className="btn btn-secondary" type="button" onClick={() => { setPollError(null); setPollAttempt((value) => value + 1); }}>重新读取任务</button></div>}
            {result && <div className={activeRecord ? "assistant-review-grid" : undefined}>
              <div className="assistant-review-summary">
                {activeRecord && <h3 className="section-title-sm" ref={answerHeading} tabIndex={-1}>回答与证据</h3>}
                {caseCorpus?.available && (needsClarification ? (clarification ? <section className="notice-info assistant-clarification" aria-label="确认症状条件">
                  <h3 className="section-title-sm">先确认一个条件</h3>
                  <p>你要找「{clarification.term}」出现的医案，还是原文明确记载没有「{clarification.term}」的医案？</p>
                  {clarification.positiveTerms.length > 0 && <p>同时仍要求本次就诊有：{clarification.positiveTerms.join("、")}。</p>}
                  <p>医案范围：{clarificationScope || "全部病系"}。没选之前不会按任何一边查。</p>
                  {canConfirmCurrentDraft ? <div className="assistant-clarification-actions">
                    <button className="btn btn-secondary" type="button" disabled={busy}
                      onClick={() => void submitQuestion(undefined, "present")}>查明确有「{clarification.term}」</button>
                    <button className="btn btn-secondary" type="button" disabled={busy}
                      onClick={() => void submitQuestion(undefined, "absent")}>查原文明示没有「{clarification.term}」</button>
                    <button className="btn btn-secondary" type="button" disabled={busy}
                      onClick={() => { if (task) setDismissedClarification(task.id); }}>暂不检索</button>
                  </div> : <p>{dismissedClarification === task?.id ? "已取消，原问题保留。" : "草稿或范围已变化，请重新提交后再确认。"}</p>}
                </section> : <p className="notice-info">
                  {policy?.clarificationReason === "unsupported_medication_filter"
                    ? "暂不支持核验同诊或同方的用药条件，未按症状单独返回结果。"
                    : policy?.clarificationReason === "conditional_query"
                      ? "这句的症状、肯否或诊次没有对齐，暂不返回候选。请保留原条件，改明确后重新检索。"
                      : "请核对医案范围，并明确需要同时出现的症状。例如：同一诊次同时出现“干咳”和“气短”。修改后重新检索。"}
                </p>) : sameVisit ? <>
                  <h3 className="section-title-sm">{sameVisit.sameSentence ? "同一句原文同时满足" : "同诊次同时满足"} · {caseCorpus.matchedCount} 条</h3>
                  <p className="section-help">
                    <strong>{sameVisit.sameSentence ? "同句条件：" : "同诊条件："}{sameVisit.requiredTerms.map((term, i) =>
                      polarityVisit?.polarity === "absent" && i === sameVisit.requiredTerms.length - 1 ? "原文明示没有" + term : term).join("、")}。</strong>
                    {searchedCategories && "范围：" + searchedCategories + "。"}
                    核验前候选 {sameVisit.candidateCount} 条。{polarityVisit
                      ? "仅使用本诊原案正文；没写不算没有，存疑、他人和跨诊记载不算证据。"
                      : "按原文保守筛选，排除否认、存疑及他人描述，可能漏检。"}
                    {sameVisit.excludedSelectedCount > 0 && "已排除不符合条件的手选医案 " + sameVisit.excludedSelectedCount + " 条。"}
                  </p>
                </> : <>
                  <h3 className="section-title-sm">{vector?.status === "applied" ? "关键词与向量候选" : "关键词候选"} · {caseCorpus.matchedCount} 条</h3>
                  <p className="section-help">
                    按诊次计，未核实是否同时满足所有条件，可能包含否定描述。
                    {snapshotCases.some(record => record.selected) && "手动选择的医案保留在第 1 页。"}
                  </p>
                  {!policy && <p className="notice-info">这是旧版检索结果。若要按同一诊次筛选，请写明需要同时出现的症状后重新检索。</p>}
                </>)}
                {result.answer && <>
                  <h3 className="section-title-sm">{answerTitle}</h3>
                  {verified && <p className="section-help">
                    {result.verificationReason === "model_abstained"
                      ? "仲景未选出引文。以下片段由程序逐字核对，包含全部检索条件。"
                      : result.verificationReason === "separate_passages"
                        ? "同一诊次的条件分散在不同原文片段中，已分别列出。本次未调用模型。"
                        : "已从本次保存的医案中逐字核对原文。本次未调用模型。"}
                  </p>}
                  {result.answerMode === "verbatim" ? result.answer.split("\n").map((line, index) => {
                    const ref = result.quoteReferences?.[index];
                    const record = ref ? snapshotCases.find(item => item.refId === ref) : undefined;
                    const repeated = ref && result.quoteReferences?.some((key, i) => key === ref && i !== index);
                    return <div className="assistant-answer" key={index}>
                      <p>{line}</p>
                      {record && <button type="button" className="assistant-source" aria-controls={REVIEW_SOURCE_ID} onClick={() => chooseReference(record, { citation: true, quote: line })}>
                        <Search size={14} />查看出处 · {record.title}{repeated && ` · 引文 ${index + 1}`}
                      </button>}
                    </div>;
                  }) : <>
                    <p className="assistant-answer">{result.answer}</p>
                    {snapshotCases.filter(record => citedEvidence.has(record.refId)).map(record =>
                      <button type="button" key={referenceKey(record)} className="assistant-source" aria-controls={REVIEW_SOURCE_ID}
                        onClick={() => chooseReference(record, { citation: true })}><Search size={14} />查看出处 · {record.title}</button>)}
                  </>}
                  <p className="section-help">{!direct && !verified && <>{result.model?.name ?? "未知模型"} · {result.model?.version ?? "版本未知"} · </>}{noQuote ? "下方医案为检索结果，未被模型引用。" : "请核对引用，勿用于临床决策。"}</p>
                </>}
                <p className="section-help">本次问题　{String(task.input_parameters.question ?? "")}</p>
                {vector ? <p className="section-help">
                  {vectorLabels[vector.status]}
                  {vector.status === "applied" && vector.partial === true && "向量仅覆盖抽样记录，关键词检索范围不变。"}
                  {vector.status === "applied" && vector.addedCount !== undefined && Number.isSafeInteger(vector.addedCount)
                    && vector.addedCount >= 0 && "向量补检新增 " + vector.addedCount + " 条候选。"}
                </p>
                  : caseCorpus?.available && corpus?.vectorRetrievalAvailable !== undefined && <p className="section-help">本次未使用向量补检。</p>}
                {caseCorpus?.conditionRetrieval?.version === 1 && <p className="section-help">
                  已保留问题原句，优先显示有原文线索的候选。{caseCorpus.categories?.find(item =>
                    item.key === caseCorpus.conditionRetrieval?.category)?.label
                      ? "本次病系：" + caseCorpus.categories.find(item => item.key === caseCorpus.conditionRetrieval?.category)?.label + "。"
                      : ""}请核对原案，不代表逐项已确认。
                </p>}
                {rewrite && <p className="section-help">
                  {result.evidence?.caseCorpus?.available === false ? "医案库不可用，未转换问题。" : rewriteLabels[rewrite.status]}
                  {rewrite.terms?.length ? ` 检索词：${rewrite.terms.join("、")}` : ""}
                </p>}
                {!clarification && result.uncertainties?.map((item, index) => <p className="notice-info" key={index}>{item}</p>)}
                {caseCorpus?.available === false && <p className="notice-info">参考医案库暂不可用，本次仅展示知识目录记录。</p>}
                {result.evidence?.truncated && !caseCorpus?.truncated && <p className="notice-info">目录关系超过本次展示上限，仅展示部分记录。</p>}
                {caseRecords.length > 0 && <h3 className="section-title-sm">参考医案 · 本页 {caseRecords.length} 条</h3>}
                {showPager && <p className="section-help">每页 {CASE_PAGE_SIZE} 条。后续页仅供查阅，不改变回答和引用。</p>}
                {caseRecords.length ? <ul className="assistant-review-choices" id="assistant-case-list" aria-busy={Boolean(browse?.loading)}>
                  {caseRecords.map((record, index) => <li key={referenceKey(record)}>
                    <button type="button" className="assistant-review-choice" ref={index === 0 ? firstChoice : undefined} aria-controls={REVIEW_SOURCE_ID}
                      aria-current={activeRecord === record ? "true" : undefined} disabled={Boolean(browse?.loading)}
                      onClick={() => chooseReference(record)}>
                      <span>{record.title}{record.visitStage && record.visitStage !== record.title ? " · " + record.visitStage : ""}
                        {vector?.status === "applied" && record.vectorOnly && " · 向量补检"}
                      </span>
                      {page === 1 && citedEvidence.has(record.refId) && <span className="status-badge assistant-cited">已引用</span>}
                    </button>
                  </li>)}
                </ul> : !needsClarification && caseCorpus?.available !== false && <p className="section-help">
                  {sameVisit ? (sameVisit.sameSentence ? "未找到同时包含全部条件的同一句原文。" : "暂无足够原文依据确认同诊次同时满足全部条件。") : "没有找到参考医案，可以更换症状、证型或分类。"}
                </p>}
                {showPager && <nav className="assistant-case-pager" aria-label="参考医案分页">
                  <button className="btn btn-secondary" type="button" aria-controls="assistant-case-list"
                    disabled={page === 1 || Boolean(browse?.loading)} onClick={() => void loadCasePage(page - 1)}>上一页</button>
                  <span role="status">{browse?.loading ? `正在读取第 ${browse.loading} 页…` :
                    pageCount === undefined ? `第 ${page} 页` : `第 ${page} / ${pageCount} 页 · 共 ${count} 条`}</span>
                  <button className="btn btn-secondary" type="button" aria-controls="assistant-case-list"
                    disabled={!canAdvance || Boolean(browse?.loading)} onClick={() => void loadCasePage(page + 1)}>下一页</button>
                </nav>}
                {browse?.notice && <p className="section-help" role="status">{browse.notice}</p>}
                {pageFailure && <div className="notice-error" role="alert">
                  <p>{pageFailure.message}</p>
                  <button className="btn btn-secondary" type="button" ref={retryChoice} onClick={() => void loadCasePage(pageFailure.target)}>重试翻页</button>
                </div>}
                {allEvidence.length > 0 && <><h3 className="section-title-sm">知识目录证据 · {allEvidence.length} 条</h3><ul className="proteomics-pathways">{allEvidence.map((item) => <li key={item.refId}><strong>{citedEvidence.has(item.refId) ? "已引用 · " : ""}{item.title}</strong><span>{item.detail}</span></li>)}</ul></>}
              </div>
              {activeRecord && <section className="assistant-review-source" id={REVIEW_SOURCE_ID} aria-label="原案对照">
                <p className="section-help">原案对照 · {page === 1 ? "本次任务保存的证据" : `第 ${page} 页补充医案，非原回答引用`}</p>
                <h3 className="section-title-sm assistant-review-source-heading" ref={referenceHeading} tabIndex={-1}>{activeRecord.title}</h3>
                {activeRecord.visitStage && activeRecord.visitStage !== activeRecord.title && <p className="section-help">诊次：{activeRecord.visitStage}</p>}
                {matchQuotes.size > 0 && <>
                  <h4 className="section-title-sm">同诊次原文依据</h4>
                  <dl className="case-reference-fields" aria-label="同诊次原文依据">
                    {Array.from(matchQuotes, ([quote, terms]) => <div className="case-reference-wide" key={quote}>
                      <dt>{terms.join("、")}</dt><dd>{quote}
                        {polarityVisit && <button className="assistant-source" type="button"
                          aria-label={"定位原文：" + terms.join("、")}
                          onClick={() => chooseReference(activeRecord, { quote })}>定位原文</button>}
                      </dd>
                    </div>)}
                  </dl>
                </>}
                {activeRecord.originalExcerpt && <label className="assistant-entity-toggle">
                  <input type="checkbox" name="sourceColors" checked={showSourceColors}
                    onChange={event => setShowSourceColors(event.target.checked)} />
                  <span>按分类标色 <small>仅标原文词语，颜色供定位，不代表人工核校</small></span>
                </label>}
                <CaseCorpusEvidenceDetail record={activeRecord} excerptFirst highlightQuote={selectedQuote} showColors={showSourceColors} />
                <button type="button" className="btn btn-secondary assistant-review-return" onClick={returnToAnswer}>返回回答与证据</button>
              </section>}
            </div>}
          </section>}
        </section>
      </div>

  </>;
}
