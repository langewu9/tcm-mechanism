import { useSearchParams } from "react-router-dom";
import { SubviewTabs, type Subview } from "../components/SubviewTabs";
import { AnalysisVisualizationGuide } from "../components/AnalysisVisualizationGuide";
import { CaseVisualizationWorkspace } from "../components/CaseVisualizationWorkspace";
import { AnalysisPage } from "./AnalysisPage";
import "../styles/intelligent-analysis.css";

export function IntelligentAnalysisPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedView = searchParams.get("analysisView");
  const view = requestedView === "cases" || requestedView === "text" || requestedView === "guide"
    ? requestedView : searchParams.has("textTask") ? "text" : "cases";
  const views: Subview[] = [
    { key: "cases", label: "医案可视化", content: <CaseVisualizationWorkspace /> },
    { key: "text", label: "证候与网络药理分析", content: <AnalysisPage /> },
    { key: "guide", label: "可视化指南", content: <AnalysisVisualizationGuide /> },
  ];

  function changeView(nextView: string) {
    setSearchParams(previous => {
      const next = new URLSearchParams(previous);
      next.set("analysisView", nextView);
      return next;
    });
  }

  return <section className={`intelligent-analysis-page${view === "cases" ? " intelligent-analysis-page--cases" : ""}`}>
    <SubviewTabs label="智能分析类型" value={view} onChange={changeView} keepMounted={false} views={views} />
  </section>;
}
