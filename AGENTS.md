# AGENTS

开始任何工作前，先按顺序阅读：

1. `docs/PRD.md`：2.0 定位、三大纯软件域全景与不做清单。不在 PRD 里的功能不做，需要时先提议修改。
2. `docs/GOVERNANCE.md`：项目专属工程治理与交付准则（模块边界、PR 序列注册表、分支编号、热点文件串行锁与独立审计打分卡；工具/Skill/Swarm 调度与模型分工以全局 `AGENTS.md` 及本文件为准）。
3. `docs/architecture-v2-roadmap.md` 与 `docs/architecture.md`：分层依赖、标准 CLI 契约与前后端约定。
4. 本次要改的模块文档 `docs/modules/<模块>.md`。
5. `docs/conventions.md`：日常开发命令、测试写法、数据安全与代码取舍。

## 项目工程与协作边界

- **Spec-first 与对齐闸门**：修改需求范围、数据含义、算法公式或架构边界前，先说明方案并获人工明确确认。已获授权任务内可直接按全局 Swarm-First 规则激活 Skill、Swarm 或并行只读调查，无需逐项二次审批。
- **分支与并行纪律**：不在 `main` 上直接改代码；新切片按 `<type>/v<maj>-<nn>-<short-slug>` 建独立任务分支，单 PR 聚焦单一可审计目标；多路并行开发遵守 `docs/GOVERNANCE.md` 的 Worktree 隔离与热点文件串行锁。
- **风险分级门控与合入**：按 `tier-map.yaml`、`make check`、`make verify-smoke` 与 `make land` 执行分级交付（T3 机械全绿、T2 机械全绿且经独立只读审计 `open_act_on: 0` 后可按规则合入；T1 与 gate 基础设施必须经人工哈希确认 `land <branch> <patch-id8>`；作者自审无效，允许跨模型只读 Swarm `@verifier` 审计；注：Stage 2 前若使用 Claude 审计须遵循当前 `scripts/land.py` 字段约定）。交付汇报须如实区分静态检查、单测、契约漂移、前端构建、运行时实测、独立审计与人工验收状态。
- **代码管事实，LLM 管判断**：`domain/` 严格零 I/O、零未来函数（必带点时截断测试）、缺失不补零不沿用前值；所有客观数据标注来源与时间戳，严禁编造数字；回测必须完整汇报样本量、日期区间、对照基准、过拟合风险与失效条件。
- **开源纯净、只读消费与隐私零入库**：本仓保持 100% 开源纯净，下游消费仓（`trading-assistant`、`knowledge-ops`、`x-content-studio`）仅通过 API/CLI 只读消费，严禁从下游会话静默修改本仓源码或 SQLite（唯一允许的受控写接口为经 `extra="forbid"` 与黑名单硬校验的脱敏档案接口 `PUT /api/valuation/dossiers/{SYMBOL}`）。新增代码与文档严禁写入个人真实持仓、仓位策略、券商/IBKR 账号与快照、API Key、个人本地绝对路径、`.local/` 或 `data/`；所有历史外部数据源（含 `data/legacy/` 与 `make import-legacy`）一律只读打开（SQLite 必须 `mode=ro`）。

## 代码风格门控

由 `backend/tests/test_style.py` 强制门控（仅作用于 `backend/app/`，`BARE_IF_LIMIT = 0`）：

1. 有 `if` 就要有 `else`。`if / elif` 链的最后也要有 `else`。该分支无事可做时写成 `else: pass`，不要省略。
