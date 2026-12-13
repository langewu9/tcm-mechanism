import { useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ArrowUpRight, MessagesSquare, ScanText, ShieldCheck } from "lucide-react";
import { AssistantExtraction } from "../components/assistant/AssistantExtraction";
import { AssistantRetrieval } from "../components/assistant/AssistantRetrieval";
import { samples, questions, searchSamples, similarVisits, labels, type DemoVisit } from "../components/assistant/assistantDemo";
import { ResearchAssistantPage } from "./ResearchAssistantPage";
import "../styles/assistant-workspace.css";

export function AssistantWorkspacePage() {
  const { state } = useLocation();
  const [params, setParams] = useSearchParams();
  const view = params.get("assistantView");
  const [visit, setVisit] = useState(samples[0]);
  const [editing, setEditing] = useState(false);
  const [request, setRequest] = useState(() => ({
    question: questions[0].text, answer: searchSamples(questions[0].text),
  }));

  // Only mount the existing server-backed page for real research and incoming drafts.
  if (view === "research" || state?.draftQuestion || state?.referenceCases) return <ResearchAssistantPage />;

  const rag = view === "rag";
  function showRetrieval(enabled: boolean) {
    setParams(enabled ? { assistantView: "rag" } : {});
  }
  function findSimilar() {
    setRequest({
      question: "与" + visit.id + " " + visit.stage + "有相同症状的医案（" + labels(visit, "symptom").join("、") + "）",
      answer: similarVisits(visit),
    });
    showRetrieval(true);
  }
  function inspectEvidence(source: DemoVisit) {
    setEditing(false);
    setVisit(source);
    showRetrieval(false);
  }

  return <section id="yz-assistant" aria-label="远志助手演示">
    <header className="ya-nav">
      <h1>远志助手</h1>
      <div className="ya-modes" role="group" aria-label="助手功能">
        <button aria-pressed={!rag} onClick={() => showRetrieval(false)}><ScanText />医案智能抽取</button>
        <button aria-pressed={rag} onClick={() => showRetrieval(true)}><MessagesSquare />RAG 检索问答</button>
      </div>
      <div className="ya-context">
        <span className="ya-private"><ShieldCheck />本地演示 · 不入库</span>
        <Link className="ya-button ya-primary" to="/assistant?assistantView=research">正式检索与模型问答<ArrowUpRight /></Link>
      </div>
    </header>
    <div hidden={rag}>
      <AssistantExtraction visit={visit} editing={editing} onEdit={setEditing} onChange={setVisit} onSimilar={findSimilar} />
    </div>
    <div hidden={!rag}>
      <AssistantRetrieval key={request.question} request={request} onSearch={setRequest} onInspect={inspectEvidence} />
    </div>
  </section>;
}
