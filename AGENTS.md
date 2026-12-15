# AGENTS

开始任何工作前，先按顺序阅读：

1. `docs/PRD.md`：定位、纯软件域全景与不做清单。不在 PRD 里的功能不做，需要时先提议修改。
2. `docs/GOVERNANCE.md`：工程治理与交付准则（模块边界、热点文件串行锁、Verification-First 分层门控与 GitHub Ruleset / `bot-path-guard`）。
3. `docs/architecture-v2-roadmap.md` 与 `docs/architecture.md`：分层依赖、标准 CLI 契约与前后端约定。
4. 本次要改的模块文档 `docs/modules/<模块>.md`。
5. `docs/conventions.md`：日常开发命令、测试写法、数据安全与代码取舍。

## 通用工程与协作铁律

- **Spec-first 对齐**：修改产品范围、数据含义、核心量化公式或架构边界前，先说明方案并获人工确认；已获批范围内的 Swarm 并行与既有 Skill 执行遵循全局 `sw` 规则，无需重复前置审批。
- **分支与热点隔离**：不在 `main` 上直接改代码；新切片按 `<type>/v5-<wave><n>-<short-slug>` 建独立任务分支（兼容历史分支前缀），单 PR 聚焦单一可审计目标；并行开发使用独立 `git worktree` 并遵守 `docs/GOVERNANCE.md §4` 热点文件串行锁。
- **验证优先与 GitHub PR 合入**：合并进 `main` 统一走 GitHub PR + 零 Bypass Repository Ruleset + 4 项 Required CI（`Backend`、`Frontend`、`OpenAPI Contract & Privacy Hygiene`、`Bot & Agent PR Guard`，由 `scripts/land.py` 只读库与 `tier-map.yaml` 驱动）+ 独立只读 Swarm `@verifier` + 人工 1-click 合并（或经 `PreToolUse` `force_ask` 确认的 `gh pr merge --merge`），无需本地 `make land` 复制哈希（作者自审无效）。
- **证据分级汇报**：每次交付区分静态检查、单测、契约漂移、前端构建、运行时实测、独立审计与人工验收，保留真实状态（`PASS` / `FAIL` / `PARTIAL` / `NOT RUN` / `PENDING`）。
- **代码管事实，LLM 管判断**：`domain/` 严格零 I/O、零未来函数（必带点时截断测试）、缺失不补零不沿用前值；回测完整汇报样本量、区间、对照与失效条件。
- **开源纯净、只读历史与隐私零入库**：严禁写入任何个人真实持仓、个人仓位策略、券商账号与快照、API Key、个人本地绝对路径、`.local/` 或 `data/`。所有历史外部数据源（含 `data/legacy/` 与 `make import-legacy`）一律只读打开（SQLite 必须 `mode=ro`）。

## 代码风格门控

由 `backend/tests/test_style.py` 强制门控（`BARE_IF_LIMIT = 0`）：

1. 有 `if` 就要有 `else`。`if / elif` 链的最后也要有 `else`。该分支无事可做时写成 `else: pass`，不要省略。
