# AGENTS

开始任何工作前，先按顺序阅读：

1. `docs/PRD.md`：2.0 定位、三大纯软件域全景与不做清单。不在 PRD 里的功能不做，需要时先提议修改。
2. `docs/GOVERNANCE.md`：项目专属 2.0 工程治理与交付准则（模块边界、PR 序列注册表、分支编号、热点文件串行锁、多模型分工与四维独立审计打分卡）。
3. `docs/architecture-v2-roadmap.md` 与 `docs/architecture.md`：分层依赖、标准 CLI 契约与前后端约定。
4. 本次要改的模块文档 `docs/modules/<模块>.md`。
5. `docs/conventions.md`：日常开发命令、测试写法、数据安全与代码取舍。

## 通用工程与协作铁律

- **Spec-first 与对齐闸门**：修改范围、数据含义、算法公式、架构边界，或调用任何 Skill / 多代理编排（`swarm`、`run_workflow`、并行子代理）前，先说明方案并获人工明确确认。
- **分支与并行纪律**：不在 `main` 上直接改代码；2.0 新切片按 `<type>/v2-<nn>-<short-slug>` 建独立任务分支，单 PR 聚焦单一可审计目标；并行开发严格遵守 `docs/GOVERNANCE.md` 中的 Worktree 隔离（最多 2 路）与热点文件串行锁。
- **模型分工与门控纪律**：日常研发与实现默认由 **Gemini 4 Neon** 主导；**除非人工明确要求，不自动派发 Claude 参与日常编码**（Claude 仅在人工指定时用于方案/框架定制或可选独立只读审计）。合并进 `main` 必须保证最新主干基线上 `make check` 全绿，并经人工明确确认放行（作者自审无效）。
- **证据分级汇报**：每次交付必须区分静态检查、单测、契约漂移、前端构建、运行时实测、独立审计与人工验收，保留真实状态（`PASS` / `FAIL` / `PARTIAL` / `NOT RUN` / `PENDING`）；仅人工可标人工验收 `PASS` 并授权合入 `main`。
- **代码管事实，LLM 管判断**：`domain/` 严格零 I/O、零未来函数（必带点时截断测试）、缺失不补零不沿用前值；回测必须完整汇报样本量、区间、对照与失效条件。
- **开源纯净、只读历史与隐私零入库**：2.0 新增代码与文档严禁写入任何个人真实持仓、个人仓位策略、券商/IBKR 账号与快照、API Key、个人本地绝对路径、`.local/` 或 `data/`（1.0 遗留本机路径清理与旧现金下限解耦按 `docs/GOVERNANCE.md` 注册表排期执行）。所有历史外部数据源（包括 `data/legacy/` 与 `make import-legacy` 读取的旧数据源）一律只读打开（SQLite 必须 `mode=ro`），严禁写入源目录。

## 代码风格门控

由 `backend/tests/test_style.py` 强制门控（`BARE_IF_LIMIT = 0`）：

1. 有 `if` 就要有 `else`。`if / elif` 链的最后也要有 `else`。该分支无事可做时写成 `else: pass`，不要省略。
