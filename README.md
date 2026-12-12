# 远志 AI Scientist

中医药理研究平台。当前运行栈由 React/Vite 前端、Django REST API、R 绘图服务和 Docker 数据库/任务服务组成。

## 当前进度 · 2026-12-13

**切换窗口做界面更新，先读 [UI 设计交接](docs/UI设计交接.md)。** 本次核对的是外置盘 `01_网站运行包` 的 `main` 分支。核对时最新提交 `c19ee71` 新增医案术语与关系覆盖统计命令，最近一次前端变更 `223ed3a` 增加了本诊证据和科研分层展示。

| 模块 | 已实现或已核实 | 下一步核对 |
| --- | --- | --- |
| 工作区 | 桌面侧栏支持收起并记忆，窄屏使用底部导航 | 桌面收起后切到窄屏，检查左侧留白及内容裁切 |
| 医案与图谱 | 按诊次或实体分批读取、按类型分列、独立大图缩放、剂量与来源回查、证治待审核、完整任务 JSON 导出 | 同名处方辨识、复杂图交叉、无临床关系时的提示 |
| 外置盘随包数据 | 参考库活动版本 7 共 5,375 条。肺纤维化 875 条诊次、307 个病例组 | 本机另一份复核库有 865 条肺纤维化诊次。两库独立，未同步 |
| 验证 | TypeScript 检查和临时 Vite 构建通过，图谱分页与映射测试 25 项通过 | 25 个前端脚本中 3 个已有断言失败。登录后页面和 R 交互图待浏览器验收 |

医案图谱入口为「智能分析 → 医案可视化 → 知识图谱」。侧栏的「网络图谱」进入网络药理页面。现存 `web/dist` 早于最新图谱源码，开发时从 `web/` 启动 Vite。

## 核心目录

- `web/`：React、TypeScript、Vite 前端；本机开发地址为 `http://127.0.0.1:5173/`。
- `python_app/`：Django REST Framework、管理后台、知识目录、医案和组学任务。
- `r_viz/`：R 图表渲染服务及经过审核的演示图素材。
- `deploy/`：原数据库启动、开发/生产 Docker Compose、Nginx、备份与恢复配置。
- `tools/`：当前数据核验、服务验收和数据库维护脚本。
- `docs/`：当前启动手册、数据规范和模块操作说明。

## 启动

Windows 本地使用原 SQLite 数据库时，运行项目根目录的 `start-all-services.cmd`。它会启动或复用 Docker、Django、Redis、R 绘图服务、任务队列和 Vite 前端，并检查服务状态。

- [Windows 启动手册](docs/Windows启动手册.md)
- [原数据库 Docker 说明](docs/原数据库Docker启动说明.md)
- [生产部署说明](deploy/README-production.md)

开发环境的 PostgreSQL Compose 位于 `deploy/compose.python.yml`；本机原 SQLite 数据库启动使用 `deploy/compose.original-sqlite.yml`。两者数据卷不同，不要混用启动命令。

## 当前结构

```text
浏览器 → React/Vite → Django REST API
                         ├─ SQLite（本机原库）或 PostgreSQL
                         ├─ Redis → Celery 分析任务
                         └─ 内部网络 → R 绘图服务
```

完整组件边界见[当前架构说明](docs/architecture-current.md)。靶点身份与物种核验见[最新数据核验记录](docs/target-species-and-project-data-audit-2026-11-03.md)。

## 开发

Python 依赖清单在 `python_app/requirements.txt`，前端使用 `web/pnpm-lock.yaml`。本地环境变量模板为 `python_app/.env.example`；生产模板为 `.env.production.example`。真实数据库、研究数据、模型文件、证书和密钥不应提交到仓库。

GitHub Actions 在 `.github/workflows/platform-checks.yml` 中分别检查 Django、SQLite/PostgreSQL 逻辑以及 Vite 前端。
