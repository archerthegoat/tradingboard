# TradingBoard 工程治理与交付准则

本文档是 `AGENTS.md` 之外的仓库级治理总纲，聚焦**架构边界、热点锁、Verification-First 门控与 GitHub Ruleset / Mode B 安全隔离**。历史 `v2.0`–`v5.0` PR 序列注册表已归档至 [docs/archive/pr-history.md](archive/pr-history.md)。

---

## 1. 开源纯净与物理隔离铁律

1. **纯软件、零个人私密数据**：仅包含公共行情/因子管道、确定性量化与风控硬门禁引擎、双通道 `tb` CLI / HTTP API 控制面、纯只读 4 工作台与通用操作 Skill（`.agents/skills/tradingboard-operator/`）。
2. **明确排除清单**：严禁托管个人持仓、券商账号/快照、个人仓位比例/现金下限、自动下单、盘中高频或新闻/X 爬虫；测试与文档统一使用 100% 合成代号或公开指数基准。
3. **跨仓与历史只读边界**：外部私有交易助手工作区对本仓源码与 SQLite 严格只读（仅经 `tb` CLI / 本地 HTTP API 消费）；历史外部数据源（`data/legacy/`）强制只读（SQLite `mode=ro`）；`make check` 严格不联网、不读本机实盘库。

---

## 2. 分层架构与数值诚实不变量

- **无环分层依赖**：`app/{cli,screens,actions}` → `app/data` → `app/domain`；`app/domain` 严禁依赖任何上层或执行 I/O。
- **`backend/app/domain/` 硬不变量**：
  - 100% 纯计算、零 I/O、零 `adjclose`、零全局可变状态、`BARE_IF_LIMIT = 0`、缺失输出 `None` + `missing_reason`（严禁补零、沿用前值或产出 `NaN`/`Inf`）。
  - AST 门控禁用全局随机状态（必须用 SHA-256 派生种子的局部 `PCG64` / `random.Random`）。
  - **冻结纯 stdlib 账本模块**（`verify_core`、`total_return`、`events_validation`、`strategy_{spec,primitives,engine,validation}`）：保持零第三方依赖，确保 `event_trials` / `strategy_trials` 4 触发器 SHA-256 哈希链逐字节连续。
  - **科学计算模块**（`quant_math`、`regime_stability`、`monte_carlo` 等）：允许 `numpy` / `scipy` / `pandas`，统一锁定 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`。
- **数据诚实与控制面边界**：
  - SP500 内部广度强制 **≥95% 成分覆盖率门禁**并披露静态成分幸存者偏差；SPX GEX 无可靠免费源时仅留扩展槽不估算；ETF 盘中大单流向标为 `Block/Active Flow Proxy`，不冒充一级市场申赎。
  - Web 看板永久 100% 纯只读（`0 useMutation`）；`tb` 控制面默认 `TB_OOS_PEEK_POLICY=human_only` 与双密钥物理隔离（`TB_AGENT_TOKEN` 限读写/刷新/Dev 试算，`TB_HUMAN_TOKEN` 独占 OOS `promote-check`/`publish`/`promote`）；`dossier/1` 经零 LLM `verify-grounding` 强制核验 PIT 与事实容差。

---

## 3. 分支与切片规范

- **命名**：新切片采用 `<type>/v5-<wave><n>-<short-slug>`（兼容历史 `v2-*`/`tb-p*`/`v3-*`/`v4-*`），PR 标题 `[<Slice ID>] <type>(<scope>): <summary>`，小步原子提交。
- **粒度**：一切片一目标，建议单 PR 净增代码 ≤300–600 行（不含自动生成 `openapi.json` / `schema.d.ts`）。历史 PR 注册表见 [docs/archive/pr-history.md](archive/pr-history.md)。

---

## 4. 并行开发与热点文件串行锁

- **Worktree 隔离**：并发编辑任务必须使用独立 `git worktree`（或 Swarm `workspace: "share"`），严禁两个 Agent 共用同一工作目录；合并后清理临时 worktree，保留分支名。
- **热点文件串行锁（严禁两路分支同时修改）**：
  - `backend/app/db.py` 与 `backend/app/schema.sql`（`MIGRATIONS` / `user_version` 顺序耦合）
  - `backend/app/main.py`、`openapi.json`、`frontend/src/api/schema.d.ts`（OpenAPI 契约链）
  - `backend/app/data/store.py` 公共签名与表契约
  - `backend/app/cli/` 顶层命令注册入口与 `backend/pyproject.toml`
  - 同一个 `backend/app/domain/*.py` 核心模块
  - 门控基础设施：`tier-map.yaml`、`Makefile`、`scripts/{land.py,check_bot_pr_guard.py,verify-smoke.sh}`、`.github/workflows/**`、`.agents/skills/verify-tradingboard/**`
- **合并同步**：合入 `main` 一律走 GitHub PR `--no-ff` Merge Commit（禁止对 `main` squash、rebase、reset 或 force-push）；另一路并行分支在合入前须同步最新 `main` 并重跑 `make check`。

---

## 5. Verification-First 治理、独立审计与安全边界

本仓遵循 **Inverse Pyramid of Trust（验证优先倒金字塔）**：把信任前移到机械层（架构约束 → 确定性静态检查/单测/CI Ruleset → 离线运行时冒烟与独立只读 `@verifier` → 精简规则），消除人工逐行复制哈希仪式。

### 5.1 机械验证与独立只读审计（Swarm `@verifier`）

1. **本地与 CI 同源门控**：每个 PR 必须通过 `make check`（`check-workflows` + `ruff` + `pytest` 含 `test_style.py` + `check-api` + `tsc`/`vitest`/`vite build`）；涉及运行时/UI/CLI 变更同步跑 `make verify-smoke` / `.agents/skills/verify-tradingboard/`。
2. **高风险独立盲审**：触及 `tier-map.yaml` 中的 `gate_infra` 或 `T1`（`domain/`、`db.py`、`schema.sql`、`deps.py`、`data/**`、`refresh.py`、`valuation/dossier`、`ops/**`、`deploy-linux.sh`）时，派发独立只读 Swarm `@verifier`（优先异构高推理模型，作者自审无效），按四维打分卡清零全部 `Blocker` / `Act On` / `Material`：
   - **Spec 一致性**：落在 `PRD.md` 与 `docs/modules/*.md` 内，版本号与标准答案同步。
   - **正确性与契约**：边界/异常路径有离线单测、零裸 `if`、`openapi.json` / `schema.d.ts` 零漂移。
   - **量化与数据防呆**：`domain/` 零 I/O、零未来函数、缺失不补零、严格遵守广度与无状态边界。
   - **开源纯净**：零个人持仓/凭据/绝对路径/`.local/`/`data/`。
3. **1-Click 合入（零复制哈希）**：公仓不依赖本地 `make land` 引擎；推送分支开 PR 并待全部 4 项 GitHub CI 全绿后，由人类在 GitHub 1-click **Merge pull request** 或在本地经 `PreToolUse` `force_ask` 1-click 放行 `gh pr merge <num> --merge`。

### 5.5 远程代理 / 模式 B 身份隔离与 Bot PR 守卫（`bot-path-guard`）

1. **模式 B（如远程代理节点）身份隔离**：严禁任何远程代理持有 Owner 个人 PAT、个人主 SSH Key 或 Repo `Admin`/`Maintain` 凭据；必须使用最小权限专用 GitHub App（`contents: write`、`pull_requests: write`、`issues: read`，严禁 `workflows: write` / `administration`）或独立机器账号。
2. **GitHub Repository Ruleset（`v2.7.0+` 零 Bypass）**：
   - **`main` 保护**：禁止直接 push、force-push 与删分支；所有改动须经 PR 通过 4 项 Required Checks（`Backend`、`Frontend`、`OpenAPI Contract & Privacy Hygiene`、`Bot & Agent PR Guard`）且仅允许 `--no-ff` Merge Commit；任何 Bot/App 绝不加入 Bypass。
   - **分支推送锁定**：远程 Bot/App 仅允许推送 `agent/**` 分支；外部私有研究工作区对公仓零写权限。
3. **Fail-Closed CI 守卫（`scripts/check_bot_pr_guard.py` + `scripts/land.py` 只读库）**：
   - CI 检出权威 `BASE_SHA` 上的 `scripts/{land.py,check_bot_pr_guard.py}` 与 `tier-map.yaml`，默认对所有 PR 强制生效（仅显式验证通过同仓非 Fork、非 `agent/*`、且 `pull_request.user` 与 `sender` 均命中 Owner 数字 ID 白名单的人类 PR 返回 `SKIPPED`）。
   - 未豁免 PR 强制校验：`agent/*` 分支前缀、禁止触及 `gate_infra`/`T1`/`domain/**`/依赖锁文件/`docs/PRD.md`、反自评（禁删测试/加 `skip`/减断言/改 `verify-*`）、体积上限（≤5 非生成文件、≤200 净增行）及 Owner `agent-ok` Issue 溯源。
