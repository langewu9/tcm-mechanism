# 远志 AI Scientist · UI 设计交接

2026-12-13 在外置盘 `main` 上完成电脑端医案排版调整。改版前的源码和交接基线为 `fab1cf0`。沿用宣纸、朱砂和暖金色，手机导航与手机布局留待后续处理。

## 本轮设计目标与验收

让研究者在同一工作区里找到医案、配置分析、核对关系来源。优先给正文、结果和证据留空间。参考了公开资料中的交互方式，以下平台不参与本地数据处理。

| 页面 | 参考与取舍 | 本地提交 |
| --- | --- | --- |
| 医案库 | 借鉴[古今医案云平台](https://tsg.ynucm.edu.cn/info/1012/1292.htm)的专病分类与二次检索、[TCMSP](https://old.tcmsp-e.com/load_intro.php?id=43)的表格筛选。常用分类置顶，列表给类别和查看按钮预留宽度，右侧同时显示临床字段。 | `0fdc197` |
| 医案分析 | 参考 [HERB 2.0](https://academic.oup.com/nar/article/53/D1/D1404/7903361?login=false) 的分步分析入口和 [BATMAN-TCM 2.0](https://academic.oup.com/nar/article/52/D1/D1110/7334089) 的表格、网络视图。横排六种方法，并排设置来源与参数。生成或打开结果后保留范围摘要，可点「调整配置」重新展开。历史列表使用任务摘要中的名称。 | `55fb47d`、`23f94d2` |
| 医案知识图谱 | 参考 [STRING](https://string-db.org/help/getting_started/) 选择节点看详情、选择关系看证据的交互。用统一坐标移动线条和标签，缩小空白区域，来源置于画布下方。保留原图谱的节点、连线、关系方向、分组和证据。 | `8420dd9` |

**复测条件**　Chromium 离线加载前端组件、构建样式和合成医案，侧栏默认展开。未连接真实医案库，未创建账号或分析任务。以下数值随数据、字体和窗口而变。

- 在 1280、1440、1680、1920 px 下，参考医案列表均可直接点「查看」。检查了关键词检索、复诊、无匹配、原文展开和转入科研助手。
- 在 1440 × 900 px 下，默认记录统计的「开始分析」按钮下缘从距页面顶部 1188 px 移到 677 px。已检查六种方法切换、调整配置时保留表单值、错误显示和历史任务恢复。
- 同一组 11 个实体、12 条关系的示例，1440 px 窗口的内嵌画布可视高度从 511 px 降到 298 px。已检查关系筛选、按实体看多诊处方、切换诊次、无关系提示、点证据返回医案及大图独立缩放。另用 27 个实体、28 条关系检查密集图的大图适配。
- TypeScript 和 Vite 构建通过。前端 25 个脚本通过 22 个，三项失败与下文基线相同。图谱分页和关系映射的 25 个隔离测试通过。真实任务下载、R 服务、复杂临床记录的剂量及来源仍需联调。

回退本轮界面时，在仓库根目录按从新到旧的顺序运行 `git revert --no-edit 23f94d2 8420dd9 55fb47d 0fdc197`。只撤销分析配置时先撤销历史名称修正。

## 新窗口从这里开始

> 请在 `/run/media/liuyif/D2328127328111A1/智链数据库/01mmdd/01_网站运行包` 工作。先读 `README.md` 和 `docs/UI设计交接.md`，检查 Git 根目录、分支和差异，再按我指定的页面做 UI 更新。保留现有图谱关系、证据、数据、权限和交互。每组改动给出可对照的预览、验证结果、中文本地提交和回退方式。

```bash
cd '/run/media/liuyif/D2328127328111A1/智链数据库/01mmdd/01_网站运行包'
git rev-parse --show-toplevel
git status --short --branch
git log -3 --oneline
```

- 若外置盘未挂载，先恢复此路径。`outputs/01_网站运行包_本机新版` 是另一套仓库，不能用它代替此处的源码或直接覆盖此处的库。
- 交接前已跟踪文件无差异。`python_app/.venv312/` 是已有的未跟踪依赖，保留原状。逐个暂存本次修改的文件，检查 `git diff --cached`。数据库、媒体、凭据、依赖、日志和构建产物不提交，截图放在 `/tmp`。
- 本机没有默认 Git 身份时，可沿用本仓库的自动化提交身份 `git -c user.name=Codex -c user.email=codex@local.invalid commit -m "中文说明"`。仅本地提交。撤销一组代码或文档用 `git revert <提交号>`，该命令不恢复数据库。

## 看当前源码效果

在项目根目录执行下列命令，适用于已有依赖且 5173 空闲的环境。项目锁定 pnpm 9.15.9，CI 使用 Node 22。

```bash
cd web
pnpm dev --host 127.0.0.1 --port 5173 --strictPort
```

已安装依赖时也可在 `web/` 运行 `node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort`。编辑 `web/src/` 后用开发服务查看效果。随包 `web/dist` 的智能分析脚本缺少「证治待审核」「打开参考医案」等当前源码文字，直接运行 `preview` 会看到旧界面。

- [首页](http://127.0.0.1:5173/) 和 [演示图库](http://127.0.0.1:5173/demo) 可以先看公开界面。首页登录状态和统计数依赖 API。
- [医案库](http://127.0.0.1:5173/cases) 和 [医案可视化](http://127.0.0.1:5173/analysis?analysisView=cases) 需要登录。先检查 [Django 健康接口](http://127.0.0.1:8020/api/v1/health/)，再检查 [Vite 代理](http://127.0.0.1:5173/api/v1/health/)。`web/vite.config.ts` 默认把 `/api/`、`/accounts`、`/django-admin`、`/static` 转给 8020，可用 `TCM_API_PROXY_TARGET` 配置。
- 交接检查时，本机 5173 和 8020 均未连通。本次没有启动服务。需要联调时先确认后端使用的库和媒体目录。参考 [原库启动说明](原数据库Docker启动说明.md) 和 [当前架构](architecture-current.md)。Windows 的 `start-all-services.cmd` 不适用于 Linux 终端。原库 Compose 与 PostgreSQL 开发配置使用不同的数据卷。

## 改哪个文件

路由以 [App.tsx](../web/src/app/App.tsx) 为准。下表文件均相对 `web/src/`，同一格里省略的目录沿用前一个文件的目录。除首页、登录、注册、验证邮件和演示图库外，工作区经 `app/RequireAuth.tsx` 进入 `components/AppShell.tsx`。

| 页面与路径 | 主要文件 | 需要保留的功能 |
| --- | --- | --- |
| 首页 `/` | `pages/HomePage.tsx`、`components/HeroScroll.tsx`、`HomeMetric.tsx` | 卷轴、移动菜单、统计加载及不可用状态 |
| `/login`、`/register`、`/verify-email` | `pages/LoginPage.tsx`、`RegisterPage.tsx`、`VerifyEmailPage.tsx` | 认证、表单校验、错误和返回路径 |
| 总览 `/dashboard` | `pages/DashboardPage.tsx`、`components/AppNavigation.tsx` | 任务跳转、登录状态、管理员可见性 |
| 药理检索 `/research` | `pages/KnowledgeExplorerPage.tsx` → `components/ResearchToolTabs.tsx` | 八个检索入口、结果与证据、空结果、导出 |
| 数据库 `/datasets`、蛋白组学 `/proteomics` | `pages/DatasetsPage.tsx`、`ProteomicsPage.tsx` | 文件来源、上传与归档、分析任务和结果 |
| 医案库 `/cases` | `pages/CaseLibraryPage.tsx` → `CasesPage.tsx` | 参考库默认打开，个人医案为子页。`?record=来源编号` 初始化检索并选择首条结果 |
| 智能分析 `/analysis` | `pages/IntelligentAnalysisPage.tsx` → `components/CaseVisualizationWorkspace.tsx`、`pages/AnalysisPage.tsx`、`components/AnalysisVisualizationGuide.tsx` | `analysisView=cases/text/guide` 对应医案可视化、证候与网络药理分析、可视化指南 |
| 网络图谱 `/visualization`、`/network-pharmacology` | `pages/NetworkPharmacologyPage.tsx`、`components/KnowledgeNetworkGraph.tsx` | 网络药理、Reactome、STRING 与任务结果 |
| 远志助手 `/assistant` | `pages/AssistantWorkspacePage.tsx`、`components/assistant/`、`styles/assistant-workspace.css` | 医案智能抽取与 RAG 检索问答演示 |
| 正式检索 `/assistant?assistantView=research` | `pages/ResearchAssistantPage.tsx`、`components/AssistantWidget.tsx` | 继续使用原检索、证据、最近任务和模型授权 |
| 演示图库 `/demo` | `pages/DemoCenterPage.tsx`、`components/RDemoGallery.tsx` | 合成演示与公开示例分开，保留预览与下载 |
| 系统管理 `/admin`、`/admin/sources` | `pages/AdminOverviewPage.tsx`、`SourcesPage.tsx` | 权限、数据源状态及操作确认 |

### 样式与响应式

- [main.tsx](../web/src/main.tsx) 中全局样式依次为 `main-utilities.css` → `app.css` → `legacy-global.css` → `legacy-product.css` → `typography.css` → `readability.css` → `workspace-layout.css`。已有宣纸底纹、朱砂按钮、金色边框。首页另载 `homepage.css` 和 `homepage-calligraphy.css`。字体、品牌图和卷轴素材在根目录 `public/`。
- 页面局部样式优先查 `styles/case-library.css`、`intelligent-analysis.css`、`case-visualization.css`、`chart-gallery.css`。修改全局 `.panel`、`.btn`、`.field` 前先查覆盖范围。`SubviewTabs.tsx` 管理键盘切换和隐藏面板，部分结果需要在切换后继续轮询。
- 桌面侧栏从 1200 px 起显示，展开 18rem、收起 5rem，状态保存在 `tcm.sidebar.collapsed`。窄屏底栏按导航数组下标取首页、检索、蛋白、分析、图谱。调整菜单顺序时同步检查移动端。
- 1280 px 起常规工作区双栏独立滚动。医案库高度和智能分析最小高度都使用 `100dvh - 168px`，医案库最小高度为 520 px。医案分析从 1200 px 起横排方法、并排配置，921 至 1199 px 保留左侧方法栏，920 px 及以下转单栏。页头变高时重点检查内容底部与滚动边界。

## 远志助手的演示范围与核对步骤

- 从工作区进入「远志助手」。演示仅在浏览器内使用 4 例、5 诊合成医案和有限词表。输入请用脱敏文本。刷新会清除草稿和核对进度。工作区照常检查登录及服务状态，演示操作不读取医案库、不提交任务、不调用模型。
- 切换 `PF-001` 初诊和二诊，核对麦冬原文与用量分别为 6 g 和 9 g。二诊「去炙甘草」应保留在原文中，抽取清单不列入本诊用药。图谱沿用六类实体配色，悬停看属性，点击核对原词。连线仅示意同诊记录，不写入正式图谱。
- `/assistant?assistantView=rag` 展示检索与引证交互。点击「复诊方药变化」和引文 2，右侧应显示二诊原文。「带入智能抽取」定位该诊。「检索相似医案」按共有症状排序，排除同一病例。可从项目根目录执行 `node web/tests/assistant-demo.cjs` 检查样例逻辑。
- 「正式检索与模型问答」、医案库、悬浮助手和总览中的原助手任务进入正式流程。正式页沿用原有检索和任务保存行为，演示草稿不随链接传入。

## 正式检索：本机仲景口语改写与原文出处

1. 在「远志助手 → 正式检索与模型问答」选择「肺纤维化」范围，或在问题里写明肺纤维化。可以试「肺纤维化医案里说老是咳，但是咳不出东西的记录」。
2. 先不勾选「用本机仲景理解口语问题」检索一次，再勾选该项、保留同一个问题重新检索。改写项默认不勾选，每次提交后重置；只将本次问题发给配置在本机环回地址的仲景 1.5B，不发送参考医案。结果会显示改写词或沿用原检索的原因。
3. 原问题始终保留在检索中。引号内的原词、指定诊次、否定条件等不交给模型改写。模型不可用、超过短超时、无合格词或改写检索无匹配时继续按原问题检索。
4. 需要证据摘录时，可另外勾选整理原案的独立授权。明确诊次且只有一条符合条件的原文时可直接显示；其他可核对场景由仲景选择候选编号，再由程序返回对应原文和出处。找不到或分不清出处时不猜，不作诊疗判断。
5. 检索命中参考医案后，正式页在宽屏并排展示「回答与证据」和「原案对照」，窄屏上下排列。「查看出处」会选中该引文对应诊次；只有在本次保存的原案摘录里逐字找到时才标亮。可单独切换医案或返回回答。对照使用原任务保存的证据，不读取其它版本，也不会再次提交、检索或调用模型。 勾选「按分类标色」可以试用病名、症状、证型、治法、方剂和药物配色。仅标记原案摘录中与本诊结构化名称或本地有限词表逐字匹配的词语，不给整段主诉、处方或剂量上色。按分句过滤否定、存疑及冲突类别，宁可漏标；不根据问题、模型回答或医案标题推断。颜色仅供定位，并不代表人工核校。引文仅在能唯一定位时标黄；同一片段出现多次时，优先唯一的整行匹配，仍有歧义则不标黄。

### 复核模型摘录与任务恢复

- 在隔离预览库中选择「肺纤维化」，输入「肺纤维化医案中，哪些原句提到了“麦冬”？」，只勾选「本次使用仲景 1.5B 摘录证据」，点击「检索并分析」。用「查看出处」逐条核对原案。模型可能不选引文，检索命中数和引用数应分别核对。
- 「填入肺纤维化示例」用于核验干咳与气短在同一诊次出现。用「一条原文依据」避免「其中一诊」被解析为初诊。先看核验前候选数，再看同诊次命中数。没有模型引文时，仍可在「原案对照」查看保存的同诊次原文依据。
- 重新打开 `/assistant?assistantView=research` 应恢复最近任务的问题和仍有效的手选病系，优先保留新草稿。模型、改写和向量补检授权均不恢复。初始对照按回答第一条有效引用核对，翻页后用「查看出处」返回已保存的诊次。键盘翻页成功后焦点回到本页首条，失败时定位到重试按钮。

## 医案图谱的当前行为

1. 打开「智能分析 → 医案可视化」。默认方法是「记录统计」，另有用药特征、关联规则、聚类分析、证治关联、知识图谱。选择「知识图谱 → 参考医案库 → 肺纤维化」，确认分类。先看已有历史任务，点击「生成知识图谱」会在当前账号保存新任务。
2. [CaseVisualizationWorkspace.tsx](../web/src/components/CaseVisualizationWorkspace.tsx) 的 `CaseResultWorkspace` 根据 `result.view === "relations"` 走 `isGraph` 分支，渲染 [CaseClinicalNetwork.tsx](../web/src/components/CaseClinicalNetwork.tsx)。同文件前面的 `AnalysisResults` 也有旧图谱代码，正常入口由前者接管。统计图另走 `RAnalysisGallery.tsx`、`RChartViewer.tsx` 和 `rWidgetDocument.ts`。
3. [图谱 API](../web/src/api/case-visualization.ts) 在 `/api/v1/research/case-visualizations/` 读取范围或创建任务。摘要可带 `graphDataDeferred`。前端向 `<任务号>/graph/` 按页请求诊次索引与所选范围，每页最多 500 条。实体搜索目前只取首批 500 个候选。快速切换要丢弃旧响应。`<任务号>/graph/export/` 下载保存的完整任务 JSON。保持同源会话、CSRF、任务归属、审计和限流。
4. 默认「按诊次」从[完整诊次索引](../web/src/components/caseVisitIndex.ts)选择。肺纤维化病例按本图谱内首次出现的来源行显示为 `PF-001`、`PF-002` 等，同一病例跨页复诊共用编号。不同任务的编号可能不同，跨图谱核对请查看原始来源。「打开参考医案」按任务和诊次回查生成时的版本。「按实体」仅展示直接相连的关系，点击关系可核对证据和来源诊次。
5. [实体分类](../web/src/components/caseClinicalEntities.ts)和[布局](../web/src/components/caseNetworkLayout.ts)按病、症、证、治、方、药分列。方剂与本诊处方同色，分别保留方剂组成和实际用药。画布、实体搜索和关系明细隐藏舌象与脉象。顶部节点和关系总数仍按完整图谱统计，JSON 导出保留原始编号和关系。空列省略，每列最多 24 个节点。内嵌图和大图各自缩放，大图支持适应窗口。
6. [构图规则](../python_app/apps/core/services/case_knowledge_graph.py) 定义 13 类临床关系。[证治映射](../python_app/apps/core/services/case_relation_mappings.py) 区分本诊证据、待审核候选和病名文献对应。保留「临床表现」与源码中的「临床表虚」两个不同标签。区分目录方药组成、本诊实际用药、剂量、加用及加药依据。不可仅凭同诊共现补造因果线。旧任务缺 `mappingVersion` 时保留重新生成提示。

## 已验证的进度与待验项

**数据基线**　按外置盘 `python_app/var/qa.sqlite3` 与 `python_app/var/case-rag/corpus.sqlite3` 只读复算，未创建账号任务。参考库活动版本 7 共 5,375 条，其中 `fibrosis_test` 有 875 条诊次、307 个病例组。本机另一份复核库为 5,365 条，其中肺纤维化 865 条。版本 ID 相同，校验值不同。外置盘语料校验值以 `8558697f` 开头，本机复核库以 `79a87cd4` 开头。两库未同步，UI 工作不执行导入或覆盖。

| 外置盘肺纤维化图谱 | 复算结果与判读 |
| --- | --- |
| 数据范围 | 875 个诊次节点，8,500 个总节点，17,943 条原始登记关系。结果区「实体关联」读的是 `relationshipCount`，对应 `edges` |
| 主图 | `clinicalEdges` 共 41,623 条，覆盖 588 个诊次。另 287 个诊次按当前规则未生成临床关系，仍在诊次索引中。逐诊复算合计一致，未触及 50,000 条临床关系上限。若选择「全部分类」，还需留意每个图谱最多纳入 1,000 条诊次 |
| 布局抽查 | 依构图顺序取前 5 个有临床关系的诊次，调用现有布局与连线路由函数，其中 2 个检测到交叉。此为算法抽查，页面可读性仍需浏览器确认 |

**UI 更新前的测试**　`tsc --noEmit`、输出到临时目录的 Vite 构建均通过。逐个运行 `web/tests/*.cjs`，25 个脚本中 22 个通过。`homepage-design.cjs:14` 仍查找静态 `counts.xxx`，当前首页按键读取 `counts?.[key]`。`target-identity.cjs:14` 和 `target-intersection.cjs:55` 的交集文案断言失败。先核对计算口径和实际输出，再决定是否调整文案或测试。图谱分页与映射两组 Django 测试使用隔离测试库，25 项通过。

**新窗口建议先复现的场景**

- [ ] 桌面展开与收起侧栏，切至 1199 px 以下，确认没有多留 5rem 左边距。对比 1280、920、390 px 下的长表格、分页、助手浮窗及分析结果区，确保菜单不遮挡内容。
- [ ] 同一病例切换多诊次，再从常用药切到多个病例的处方。桌面按实体查看处方时优先显示诊次和病例编号，信息不足时回退为「实际处方」或「实际加减方」。用真实授权样本核对来源和剂量是否串诊。
- [ ] 选择稀疏和密集诊次，检查线段交叉、穿过节点、文字遮挡和缩放后错位。保留关系方向与证据。切到无临床关系的诊次，确认能区分空结果、加载中和读取失败。
- [ ] 测试历史任务恢复、关系筛选、来源回查、大图开关与下载。R 图表分别检查交互加载、静态预览和重试。完整服务联调待验。

### 可重复的检查

从项目根目录运行，临时构建和诊断记录留在 `/tmp`。

```bash
out=$(mktemp -d /tmp/yuanzhi-ui.XXXXXXXX)
(
  cd web || exit 1
  node node_modules/typescript/bin/tsc --noEmit || exit 1
  node node_modules/vite/bin/vite.js build --configLoader runner --outDir "$out/dist" || exit 1
  failed=0
  for spec in tests/*.cjs; do
    if ! node "$spec"; then
      echo "未通过 $spec"
      failed=1
    fi
  done
  exit "$failed"
)
(
  cd python_app || exit 1
  DJANGO_DEBUG=true DATABASE_URL=sqlite:///:memory: CASE_RAG_DATABASE_URL=sqlite:///:memory: \
  RUNTIME_LOG_DIR="$out/logs" MEDIA_ROOT="$out/media" SOURCE_SCHEDULED_PREVIEWS_ENABLED=false \
  .venv312/bin/python -B manage.py test apps.core.tests.test_case_graph_paging apps.core.tests.test_case_relation_mappings --noinput
)
```
