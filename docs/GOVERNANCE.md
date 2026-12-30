# TradingBoard v23 演进与工程治理准则

> **v23 精简里程碑（Migration #36 `user_version = 36`）**：
> - PR 1–2：扁平化 `/portfolio` 研究档案柜 + 截面因子引擎（`domain/cs_factors.py`，`GET /api/quant/{cross-section,factors}`，Tier A `clean` vs Tier B `live_rank_only`）。
> - PR 3：`strategy-proto-v1.6` 严格 Dev 门禁（活动度、暴露匹配静态基准、`Calmar`/`MDD`/`UPI`、3.0× 成本容忍、无条件计入已归档遗留行的 `DSR M`）与 `strategies {retire-legacy,register-pillars,rerun-v16}` CLI。
> - PR 4（本变更）：退役 Events 验证栈与 Monte Carlo 模拟栈（历史 SQLite 表 `events`/`event_trials`/`strategy_trials`/`strategies`/`cs_forward_ledger` 严格只读保留，零 `DROP TABLE`），将共享纯原语抽离至 `domain/series_core.py`，删除负超额 P3 影子并升级为 `tb.production_signals/2`（D2 Option A：未晋升仅输出描述性体制标签 + Tier A `F1_MOM + F2_LOW_RISK` 领跑板块），并将 `/quant` 重建为单页 4 卡工作台（`/quant/lab` 与 `/events` 重定向至 `/quant`）。

本文档是 **`AGENTS.md` 与代码风格门控之外，独属于本仓库演进期的工程治理与交付总纲**。它管辖范围边界、模块化分层、PR 序列与分支编号、并发与 Worktree 规则、Gemini 执行与异构盲审政策，以及基于 `tier-map.yaml` 与 `make land` 的风险分层门控。

---

## 1. 项目边界与开源纯净铁律

1. **纯软件、零个人私密数据、单口回环 Caddy + 双平面物理隔离、可插拔解耦**：
   - **单口回环分流层（`tb-caddy-proxy.service` on `127.0.0.1:4200`）**：轻量 Caddy 零公网端口、零注入 `X-TB-*` 令牌、`auto_https off`，按前缀将 `/ai/*`（`flush_interval -1` 真无缓冲 SSE）反代至 Sidecar `:4201`、其余 `/*` 反代至 Core `:4202`（未装 Caddy 时 Core 兼容直绑 `:4200`）。
   - **确定性量化核心（Core `:4202` / 兼容 `:4200`）**：100% 独立可用的个人中低频风控雷达、客观事实底座、五大开源蒸馏宏观/结构观察引擎（`domain/macro_dimensions.py`）与低自由度基准/防御规则数学证伪引擎（v8.0 Obsidian Telemetry 3-Tab 核心导航：`市场` · `实战雷达` · `量化验证`，`/valuation` 退役并重定向至 `/radar` + 全局 Ticker Inspector 抽屉），严格保持 **`0 LLM`、`0 个人持仓`、浏览器侧 `0 useMutation` / `0 /api/*` 写操作与 `0 内置新闻爬虫`**；对外暴露受 `TB_AGENT_TOKEN` 保护的被动结构化推送与辅助写接口（`PUT /api/watchlist/sync`、含技术指标的 `GET/POST/PATCH/DELETE /api/watchlist/triggers*`、`POST /api/news/{briefs,metrics}`、`pinned_portfolio_presets`、`sector_playbooks` 与 `valuation_dossiers` `pending_review` 审核流），并在领域层严格分离 **Event（风控/抄底预警模式）** 与 **Strategy（可执行模型 `target_exposure/1` + `GET /api/strategies/combine` + 未来 Phase 2 ML 契约兼容）**。
   - **Active DeepSeek Command Harness & Notifier（`sidecar/` on `:4201`）**：独立 ASGI 进程，仅持 **`TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`（或 `DEEPSEEK_KEY_FILE`）+ 可选只读纯百分比权重文件 `TB_PRIVATE_HOLDINGS_FILE` + 可选标准库 SMTP/Gmail 凭据（`TB_SMTP_PASSWORD_FILE`）**，硬拒绝/忽略 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与任何 SQLite 直接写操作；`holdings_overlay.py` 实行 fail-closed 校验（严禁任何美元净值/现金/股数/成本/盈亏/账号字段）；严格执行 **3 Permission Rings**（Ring 0 自动只读与无状态计算；Ring 1 仅在人工点击 1-Click Confirm Card 后由全站唯一 T1 客户端 `frontend/src/api/sidecar.ts` 发送 CSRF 保护 `POST /ai/actions/{id}/confirm` 代理执行并 `<200ms` 精准刷屏；Ring 2 物理不可达）；`sidecar/notifier.py` 使用 100% 标准库 SMTP/Gmail 发送严格脱敏摘要与 24h 去重告警，零私有推送厂商锁定。
   - **明确排除在外（严禁在 Core、公仓或邮件摘要内实现、入库或输出）**：个人美元级持仓与成本明细、个人仓位金额门槛、券商/IBKR 账号与原始快照、含个人资金的双穿透风控、自动下单、盘中高频行情、内置新闻爬虫与 X/社交舆情抓取器、绕过 `TB_HUMAN_TOKEN` 自动揭封 OOS 或晋级、未经人类一屏二次审核自动覆盖 `active` 估值研究档案。
   - 通用单向私有同步桥（`scripts/sync_private_bridge.py`）保持 100% 开源纯净（全部路径走 CLI 参数 / 环境变量，零本机路径硬编码）：在操作者本机剥离券商快照为纯百分比 `holdings_weights.json` 送往 Sidecar `:4201`，将 TradingView `plan + portfolio` 与 GrokBot 简报/指标单向推送至 Core `:4200`；观察池所需标的列表仅通过 CLI / API 或 `.gitignore` 隔离的 `.local/` 读取；文档与测试中的个股/ETF 示例一律采用 **100% 合成代号**（如 `STOCK_GROWTH`、`STOCK_CYCLE`、`STOCK_SAAS`、`STOCK_NEW`、`ETF_BROAD`）及公开市场指数/宏观/行业基准。
   - **1.0 历史遗留收口状态（已全部完成）**：
     - 本地路径清理切片 `V2-00d`（`.cursor/permissions.json`、`.cursor/sandbox.json` 取消追踪及 `import_legacy.py` 参数化）已合入 `main`。
     - 市场页 1.0 `tiers.py`（`TIERS` / `cash_floor`）与遗留现金下限字段已在 `TB-P2`（前端）与 `V2-99`（后端 `Environment` 与模块退役）彻底解耦移除。
     - 遗留 `valuation.py` 个人策略字段（`play / ladder / decision / role / latest_plan` 与预设 `BANDS`）已在 `TB-P3a`/`TB-P3b` 彻底剥离并重构为无状态研究台；其余 1.0 冻结未路由后端模块（`plan`、`news`、`chart`、`backtest`、`analysis`、`decisions`）于 `V2-99` 一次性退役。
2. **跨项目只读隔离**：
   - 外部私有消费工作区对本仓库具有**严格只读边界**，仅通过只读快照、标准 `tb` CLI 或本地 HTTP API 消费本仓输出；禁止从消费会话直接修改本仓库源码。
3. **数据与隐私红线**：
   - 新增代码、测试与文档严禁包含真实持仓、券商快照、API Key、个人本地绝对路径、`.local/`、`data/` 或 `.env`。
   - 所有历史外部数据源（包括 `data/legacy/` 与 `make import-legacy` 读取的源目录）一律**只读访问**（SQLite 必须 `mode=ro`），严禁写入源目录。
   - 测试一律使用合成或脱敏 fixture，且 `make check` 严格不联网、不调用本机实盘/外部 CLI。

---

## 2. v2.3 覆盖范围与模块化设计

### 2.1 6 页精细体系、底层引擎与数据诚实不变量

| 模块 / 页面 | 交付阶段 | 核心职责与边界 |
| --- | --- | --- |
| **页 1：总览（Regime 驾驶舱）** | `TB-P2`（事件联动 `TB-P4`） | 趋势 / 广度 / 波动 / 信用四维客观状态灯号（标出相对前一日状态切换与 `as_of`）+ 与事件回测引擎共用判定函数的过硬门槛宏观事件提示 |
| **页 2：市场广度与结构** | `TB-P1` / `TB-P2` | 大小盘与等权背离（`SPY/QQQ/IWM`、`RSP ÷ SPY`、`QQQ ÷ SPY`、`RUT ÷ NDX`）+ SP500 内部广度（`20EMA / 50MA / 200MA` 占比、52 周新高-新低、进攻/防守比） |
| **页 3：波动、信用与期权 IV 曲线** | `TB-P1` / `TB-P2` | CBOE 官方免费每日 CSV（`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW` 期限结构倒挂判定与 1Y/5Y 分位；SPX 日频 `SM_SPX_GEX` / `SM_SPX_DIX` 仅接入 SqueezeMetrics 免费公开 `DIX.csv`，限于 SPX）+ 信用与跨资产流动性（`MOVE`、`HY_OAS`、`HYG ÷ IEF`、`NFCI`、`SOFR`、`DXY`、`USDJPY`、收益率曲线、铜金比、原油、黄金） |
| **页 4：聪明钱与板块轮动** | 已含底座 + `TB-P1` / `TB-P2` / `TB-S1–S4` | CFTC COT 机构持仓分位独立面板（`ES / NQ / 黄金 / 美债 / 美元`）+ 长桥核心指数 ETF 与扩展核心赛道大单资金分布 + 11 SPDR 与 17 核心赛道 RRG 轮动 |
| **页 5：动量与扫描（Screener）** | `V2-02`～`V2-03h` 已落地，`TB-P2` 纳入 6 页导航 | SP500 + 自建科技篮子双标签自动归类与 SPMO v3 强趋势 + 回调 + 流动性/财报窗口过滤（`tb momentum scan` + `GET /api/screens/momentum`） |
| **页 6：观察池估值研究台（无状态）** | `TB-P3` | 先剥离 `valuation.py` 个人策略字段；提供观察池横向对比（财务质量、5 年关键倍数分位、30/90 天 EPS 一致预期修正方向、财报倒计时）+ 按商业模式分类型（成熟盈利 / 强周期 / 高增速或高 CapEx / 新股前瞻期）客观估值详情、无状态情景计算器及公开 ETF 成分权重只读导出 CLI |
| **数据管道与事件流回测** | `TB-P0a`、`TB-P0.5`、`TB-P1`、`TB-P4` | FMP + 长桥 `global` 回退与限流熔断 + FRED + CBOE + 只读历史索引（`tb legacy check`）；声明式事件流回测引擎（`tb event-backtest --spec`） |

**强制数据诚实与质量门禁不变量**：
1. **SP500 内部广度覆盖率门禁**：广度聚合强制 **≥95% 成分覆盖率门禁**（不足则阻断出数或标为不可用），并在界面与 CLI 中显式标明静态成分列表可能存在的幸存者偏差。
2. **SPX GEX / DIX 免费公开源边界**：仅接入 SqueezeMetrics 免费公开 `DIX.csv` 日频序列（`SM_SPX_GEX` / `SM_SPX_DIX`，**仅限 SPX**）；明确标注为基于 EOD 持仓量静态方向假设的波动体制参考，**非点位支撑/阻力墙**；严禁以脆弱爬虫或付费估算冒充 QQQ/个股 Gamma。
3. **ETF 资金流命名边界**：长桥接口拉取的 `SPY / QQQ / IWM / RSP / HYG / TLT` 资金流必须诚实标注为「**盘中大单/主动流向（ETF Block/Active Flow Proxy）**」，**严禁冒充 ETF 一级市场官方申赎净流入（Creation/Redemption Flow）**。
4. **估值事实 / 无状态情景 / 已发布研究档案分离（v2.5 修订）**：
   - `tb valuation facts` 仅输出客观财务质量、历史倍数分位、EPS 修正与财报日历；
   - `tb valuation calc --spec` 与 `POST /api/valuation/calc` 保持 100% 纯函数无状态反算，绝不写库；
   - **已发布估值研究档案（`valuation_dossiers` / `dossier/1`）** 仅保存在 gitignored 的本地运行库 `data/tradingboard.sqlite` 中按版本只增不改存档，仓库内严禁存放真实个股档案种子；明确区分 **「估值研究目标价」≠「个人挂单价格梯」**，Pydantic 全层 `extra="forbid"` + 仓位/交易指令词黑名单直接返回 `422` 拒收任何持仓、股数、成本、仓位或买卖指令；TradingBoard 永不调用 LLM；v4.0 起 `tb` CLI 升级为受控双通道（`--db`/`--api`）Agent 控制面，Web 看板永久保持 100% 纯只读（`0 useMutation`）；v5.0 Wave D1 起控制面升级为双密钥物理隔离（`TB_AGENT_TOKEN` 仅限只读、数据刷新与 Dev 试算；`TB_HUMAN_TOKEN` 独占 OOS 揭封 `promote-check` / `publish` / `promote`，且 `TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed），并由 Wave D4 零 LLM `verify-grounding` 确定性核验事实容差与 PIT 时间线，配合 4 触发器不可篡改账本硬约束。
5. **公开 ETF 权重只读导出**：导出如 `ETF_BROAD` 等公开成分权重与 `as_of` 时间戳，不含任何个人组合权重。

### 2.2 分层依赖与代码约束

- **无环分层依赖**：
  - `app/cli`、`app/screens`、`app/actions` 可依赖 `app/data` 与 `app/domain`（必要时经 `app/analysis`）；
  - `app/data` 仅可依赖 `app/domain`；
  - `app/domain` **不依赖任何其他层**。
- **`backend/app/domain/`（v4.0 数值边界与冻结分级）**：
  - **全层通用铁律**：100% 纯计算、零 I/O、零 `adjclose`、零全局可变状态、`BARE_IF_LIMIT = 0`、失败闭环（缺失输出 `None` + `missing_reason`，严禁输出 `NaN`/`Inf`）；**AST 门控全面禁止全局随机状态**（`np.random.seed`、`np.random.rand`/`randn`/`normal`、`random.seed` 等），随机算法必须使用 SHA-256 派生种子的局部生成器（`np.random.Generator(np.random.PCG64(...))` / `random.Random(...)`）；可调参数的算法必须声明模块版本号与默认参数，改动规则即升级版本号并同步更新标准答案测试。
  - **v3.3 冻结纯 stdlib 模块**（`verify_core.py`、`total_return.py`、`events_validation.py`、`strategy_spec.py`、`strategy_primitives.py`、`strategy_engine.py`、`strategy_validation.py` 及 `_sv_*` 拆分子模块）：对历史 `strategy-proto-v1.0`/`v1.1`/`v1.2` 与 `event_trials` 保持纯 stdlib 冻结，确保历史 SHA-256 哈希链逐字节连续。
  - **v4.0 / v5.0 / v6.0 数值科学计算与向量化模块**（`quant_math.py`、`regime_stability.py`、`monte_carlo.py`、非账本横截面向量化模块及 v6.0 独立版本门控的 **`strategy-proto-v1.3`** 50× NumPy 向量化路径）：授权使用 PyPI 预编译 **`numpy` + `scipy`**（明确排除离线 LightGBM / Qlib ML Alpha 挖掘工厂）；任何改变浮点舍入次序的策略验证向量化**必须**通过协议版本升级（`strategy-proto-v1.3`）与旧账本物理隔离；系统服务与 CI 统一注入 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1` 保障确定性与内存边界。
- **`backend/app/cli/`**：提供 `cd backend && uv run python -m app.cli ...` 与 `tb` 入口；默认输出结构化 JSON，强制包含标准信封字段：
  - `schema_version`、`command`、`as_of`（最新完整交易日）、`generated_at`（UTC ISO-8601）、`data`、`warnings`（数组，无告警时为 `[]`），并支持 `--format md`；v4.0 增量支持结构化错误信封 `tb.error/1`、10 语义退出码与 `--db`/`--api` 双通道控制面。
- **数据缺失语义**：缺失即缺失，不补零、不沿用前值、不静默吞错；外部 CLI/API 认证过期必须返回明确可操作提示且不中断批次中其余标的。

### 2.3 历史遗留未路由后端代码策略（`FROZEN`）

- 1.0 时期已下线前端入口的后端模块中，**`valuation` 将在 `TB-P3` 解除冻结**，先行剥离 `play / ladder / decision / role / latest_plan` 等个人策略耦合后再重构为无状态估值研究台。
- 其余 1.0 未路由遗留模块（`plan`、`news`、`chart`、`backtest`、`analysis`、`decisions`、`memo`、`positioning` 旧路由）在 v2.3 开发期继续标记为 **`FROZEN`**（不扩展、不与新模块耦合），待核心功能稳定交付后在 **`V2-99`** 一次性安全退役清理。

---

## 3. PR 序列注册表、Slice 编号与分支规范

> **公仓干净基线与历史归档说明（v2.7.0）**：公开仓库 `archerthegoat/tradingboard` 自 **`v2.7.0`**（干净单根提交 `726b301`，已完整包含 `V2-00a`～`v2.6.0` 与任务 B `tb` CLI 稳定契约）起步；下表所列 `v2.7.0` 之前的历史分支与 commit SHA 均完整保留在私有归档仓 `archerthegoat/tradingboard-archive` 中。

### 3.1 命名与切片粒度规则

- **Slice / PR 编号**：v2.0 已合入切片沿用 `V2-<NN>`；v2.3/v3.x 切片采用 `TB-P<X>` / `v3.*`；v4.0 采用 `v4-*`；v5.0 按波次采用 `v5-<a|b|c|d><n>`；v6.0/v6.1 采用 `v6-w<n>[a|b|f]` / `v6.1-w<n>`；v7.0 采用 `v7-w<n>[a|b]`；v8.0 `/max` 演进按波次与职责采用 `v8-w<n>-<slug>`（如 `v8-w1-docs-tiermap`、`v8-w1-domain-dimensions`、`v8-w1-db-migration28`、`v8-w1-ops-caddy-gmail`、`v8-w1-fe-obsidian-core`）。
- **分支命名**：v8.0 新切片采用 `<type>/v8-w<n>-<short-slug>`（`<type>` 为 `feat`、`fix`、`perf`、`docs`、`chore`、`refactor`），兼容历史 `v2-*` / `tb-p*` / `v3-*` / `v4-*` / `v5-*` / `v6-*` / `v7-*` 分支命名。
- **PR 标题**：`[<Slice ID>] <type>(<scope>): <imperative summary>`。
- **Commit 信息**：小步原子提交，`<type>(<scope>): <imperative summary>`，一次提交只做一件事。
- **单 PR 体积控制**：严格一切片一目标，建议单个 PR 净增代码控制在 **300–600 行**内（不含自动生成的 `openapi.json` / `schema.d.ts` 与测试 fixture），确保独立审计可逐行深挖。

### 3.2 已完成历史基线（v2.0，`V2-00a`～`V2-03h`）

| Slice ID | 分支名 | 核心交付与模块范围 | 前置依赖 | 默认执行方 | 审计 / 验收 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| **V2-00a** | `fix/structure-support-test` | 恢复 `structure_signal.confirmed_on` 对经典转折点结构的路由与单周去重，使 `main` `make check` 恢复全绿 | 无 | Gemini 4 Neon | Claude Opus 审计 PASS | **已合入 `main`** |
| **V2-00b** | `feat/longbridge-daily-fallback` | FMP 返回空数组或 `HTTP 404/402/429` 时自动回退 `longbridge.fetch_daily`，Token 过期输出 `longbridge_auth_required` 提示且不中断批次 | V2-00a | Gemini 4 Neon | Claude Opus 审计 PASS | **已合入 `main`** |
| **V2-00c** | `docs/v2-init` | 落盘 `docs/GOVERNANCE.md`，对齐精简版 2.0 `PRD.md`、`architecture-v2-roadmap.md`、`conventions.md`、`AGENTS.md`、`README.md` 与 `tradingboard-operator` Skill | V2-00a, V2-00b | Gemini 4 Neon | Claude Opus 审计 PASS | **已合入 `main`** |
| **V2-00d** | `chore/v2-00-clean-local-paths` | 取消追踪并 `.gitignore` 历史 `.cursor/permissions.json` 与 `.cursor/sandbox.json`；将 `backend/scripts/import_legacy.py` 路径改为环境变量/命令行参数（零本机路径默认值） | V2-00c | Claude | Gemini 4 Neon XHigh 审计 PASS | **已合入 `main`** |
| **V2-01** | `feat/v2-01-cli-snapshots` | 建立 `backend/app/cli/` 底座、在 `pyproject.toml` 注册 `tb` 入口与标准 JSON/MD 信封；交付 `tb snapshot market`（纯客观态与读数，不含遗留现金下限）与 `tb snapshot sectors` | V2-00c | Claude | Gemini 4 Neon XHigh 审计 PASS | **已合入 `main`** |
| **V2-02** | `feat/v2-02-momentum-core` | 编写 `docs/modules/momentum.md`；实现 SPX+自建科技篮子双标签自动归类、数据覆盖核验与 `domain/momentum.py`（v1 回调扫描引擎 + 基准测试） | V2-01 | Gemini 4 Neon XHigh | Claude Opus 审计 PASS | **已合入 `main`** |
| **V2-03** | `feat/v2-03-momentum-surface` | 交付 `tb momentum scan` CLI、`GET /api/screens/momentum` 接口（同步 `make api`）与前端动量榜第 3 页 | V2-02 | Claude | Gemini 4 Neon XHigh 审计 PASS | **已合入 `main`** |
| **V2-03b** | `feat/v2-03b-momentum-v2-spmo` | 升级动量榜至规则 `v2`：SPMO 风险调整 × 三周期（20/60/250 剔 21）加权横截面 Z-Score、标准 11 板块与科技/AI 细分独立 Top 3、动量总榜与回调买点解耦 | V2-03 | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03c** | `feat/v2-03c-spx-longbridge-refresh` | 修复长桥美股连字符代码（`BRK-B`/`BF-B`），新增 FMP 429 批次熔断、`refresh_spx_bars` 并行长桥增量刷新与 `make refresh-spx` | V2-03b | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03d** | `chore/v2-03d-ci-docs-polish` | 升级 GitHub Actions CI/CD（分层门控 + 隐私卫生校验 + Tag Release + Dependabot）、完善 README 与仓库模板、更新治理文档执行分工政策 | V2-03c | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03e** | `feat/v2-03e-momentum-gics-xl-only` | 补齐 510 只标的官方 GICS 11 行业映射（`spx_sectors.json`，零未归类），动量榜页面与 CLI 彻底收口为纯标准 11 行业展示 | V2-03d | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03f** | `fix/v2-03f-flows-backoff-and-spx-catchup` | 修复长桥大单资金流并发超限（降并发 + 指数退避 + 跳过当日已入库 + 核心板块 ETF 优先） | V2-03e | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03g** | `feat/v2-03g-momentum-v2-1-ranks-streak-picks` | 动量榜 `v2.1`：点时 O(1) 1/5 日排名变动、连续在榜/新进标记、趋势状态与过滤破位、行业内排名、代码搜索、点击排序与前 10 精选买点（最多 2 只） | V2-03f | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |
| **V2-03h** | `feat/v2-03h-momentum-v3-60-126-250-top20` | 动量榜升级规则 `v3`：剔除 20 日短线反转噪音，改用 `60d 40% / 126d 35% / 250d剔21 25%` 三周期中线阶梯权重，默认聚焦 Top 20 与 Top 20 在榜口径 | V2-03g | Gemini 4 Neon | `make check` + 人工确认 | **已合入 `main`** |

### 3.3 v2.3 阶段 PR 序列注册表

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **前置对齐** | `docs/v2-3-roadmap-align` | **T3** | 对齐 `PRD.md`、`GOVERNANCE.md`、`architecture-v2-roadmap.md`、`conventions.md` 与 `.github/PULL_REQUEST_TEMPLATE.md` 至 v2.3 6 页规划、无状态边界与风险分层门控 | `V2-03h` | `make check` + 人工确认合入（自举期） | **已合入 `main`** |
| **TB-P0a** | `feat/tb2-slice-a-refresh-slim` | **T1** | 收口 Slice A：`LONGBRIDGE_REGION=global`、FMP HTTP 200 空日线自动回退长桥、`_scale_break` 跨源重叠日 >8% 阻断、`AuthError` 引导、日刷瘦身、FMP 402/429 降级与 `--spx`/`symbols` 无 key 防护 | 前置对齐 | 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P0b** | `feat/tb-p0-verify-and-land-gate` | **T1** | 先加载 `pstack-antigravity` 再调用 `create-verification-skill`，基于实证生成 `.agents/skills/verify-tradingboard/`；落盘 `tier-map.yaml`、`scripts/verify-smoke.sh`（`make verify-smoke`）与机械 `make land` 门控底座 | `TB-P0a` | `verify-tradingboard` 实测 + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P0.5** | `fix/tb-p0-5-spx-rate-limit` | **T1** | 根治 500 股日刷 429 级联雪崩：FMP `/eod-bulk` 探测 + 全局令牌桶限速 + 增量 `OVERLAP_DAYS` + 首次回补限额分批 + 长桥单 worker 串行熔断 | `TB-P0b` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P1** | `feat/tb-p1-core-data-cli` | **T1** | CBOE 官方免费 CSV IV 曲线与 1Y/5Y 分位（GEX 预留槽）+ 长桥核心指数 ETF 大单资金代理 + SP500 内部广度（≥95% 覆盖率门禁与幸存者偏差标注）+ 公开 ETF 成分权重只读导出 CLI | `TB-P0.5` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P2** | `feat/tb-p2-six-page-split` | **T2** | 前端页面 1–5 精细拆分（拆分 `MarketPage`，前端解耦旧 `cash_floor` 展示）；真实浏览器零报错 + 截图验收 | `TB-P1` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **TB-P2.5** | `feat/tb-p2-5-momentum-v4-swing-quality` | **T1** | 动量榜升级 `v4`：63/126/252 对数斜率 × $R^2$ ÷ $\sqrt{\text{下行波动}}$、1%/99% 缩尾、253 日准入与 Stage-2 趋势判定 | `TB-P2` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P2.6** | `fix/tb-p2-6-momentum-alignment-and-launchd` | **T1** | 动量宇宙 80% 对齐回退保护 + `launchd` 定时串联 `make refresh-spx SOURCE=longbridge` | `TB-P2.5` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P2.7** | `feat/tb-p2-7-linux-systemd-deploy` | **T1** | Linux `systemd` 模板、三层护栏 `scripts/deploy-linux.sh`、`Makefile` `systemd-*`/`deploy` 目标与 `docs/deployment.md` | `TB-P2.6` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P3a** | `feat/tb-p3a-stateless-valuation-engine` | **T1** | 剥离旧 `valuation.py` 个人策略字段与 `BANDS`；交付 `v2.0` 无状态估值引擎、Migration #12 `estimate_snapshots` 与 `tb valuation facts/calc` CLI | `TB-P2.7` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **TB-P3b** | `feat/tb-p3b-valuation-studio-ui` | **T2** | 交付页 6 无状态观察池估值研究台（横向对比、4 类商业模式视角、高峰低 PE 陷阱标红、近 4 季财务质检与无状态情景计算器）；孤立真机浏览器验收通过 | `TB-P3a` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **TB-P4** | `feat/tb-p4-event-backtest` | **T1** | 编写 `docs/modules/events.md`；交付纯函数 `domain/events.py`（`v1.0`）、Migration #13 `events` 表、`/api/events` 硬门槛与 `event_ref` 版本绑定、`tb event-backtest --spec`、`tb legacy check`（`mode=ro`）与页 1 总览过门槛事件提示 | `TB-P3b` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **V2-99** | `chore/v2-99-retire-legacy-routes` | **T1** | 一次性退役剩余冻结 1.0 未路由后端模块（`plan`/`decisions`/`news`/`backtest`/`analysis`/`chart`/`tiers`/`risk_book`/`structure`）、清理旧单测与 `/api/screens/market` 遗留 `cash_floor` 并同步 OpenAPI 契约（因删除旧单测文件与 `tiers.py` 机械升级 T1 人工放行） | `TB-P4` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.4.0** | `docs/v2-4-0-design-preview` | **T3** | `docs/design/v2.4-preview.html` 三风格交互视觉预览（研报纸张 / 高密度浅色终端 / 柔灰线性含暗色、页 1 + 页 4 首屏重排） | `V2-99` | `make check` + T3 `make land` | **已合入 `main`** |
| **v2.4.1** | `perf/v2-4-1-read-path-cache` | **T1** | 极速读路径与零卡顿缓存：Migration #14 `meta.generation`、`ReadConn`（`query_only=ON`/`mmap`/`cache`）、Memo v2（无死锁单飞/LRU/ETag/GZip）、移除 `GET /sectors` 写盘、`sector_detail` 尾段限窗、`GET /api/status`、`tb warm` 刷后预热与前端防闪烁/预取 | `v2.4.0` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.4.3a** | `feat/v2-4-3a-shell-sectors-market` | **T2** | 全局壳层（44px 顶栏新鲜度指示器 + 立即补拉 Popover、`⌘K` 命令面板、`?` 快捷键表、捕获阶段热键与 Esc 栈、路由懒加载、公共组件）+ 页 4 板块首屏 58/42 停靠检视/双向联动/11 列对齐 + 页 1 总览结论条与 16 行紧凑表（配色 `index.css` 零改动） | `v2.4.1` | `make check` + `verify-smoke` + `1440×900` 浏览器验收 + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **v2.4.2a** | `feat/v2-4-2a-yahoo-bars-macro` | **T1** | 零付费 FMP 日线/宏观刷新与新鲜度账本：原生 `httpx` Yahoo v8 适配器（1.5 req/s 抖动 + 429/999 退避与 5 次熔断）、固定代码映射与商品前月期货全量切换、拆股自愈与未解释断点隔离、长桥 30 日 120 标的预算制不复权备用、Migration #15 `dataset_freshness` + `longbridge_symbol_budget`、完整 `/api/status.freshness`、`--catchup` / `--rebackfill-yahoo`、NYSE 交易日历 SLA 退出码与 `08:15` 补拉定时任务 | `v2.4.3a` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.4.3b** | `feat/v2-4-3b-pages-freshness` | **T2** | Tier-2 顶栏新鲜度账本与 `useStale`、`SyncedLineCharts` 联动图原语 + 广度 / 波动与信用（三线期限曲线 + 首屏信用表去饱和）/ 动量榜（URL 筛选 + 480px 检视抽屉）/ 估值研究台（对比/检视双模 + 事实/情景边框区分与非官方标注），配色 `index.css` 零改动 | `v2.4.2a` | `make check` + `verify-smoke` + `1440×900` 浏览器验收 + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **v2.4.2b** | `feat/v2-4-2b-edgar-calendar-holdings` | **T1** | 零 FMP 财报/日历/持仓收官：Migration #16（`financial_facts` 点时表、`edgar_submissions`、`estimate_snapshots.source`、`earnings_calendar` 时段/状态/来源）、纯域 `domain/edgar_facts.py`（概念回退链、YTD 差分、`Q4=FY−9M`、`filed<=as_of` 点时重述、推导 Q4 EPS 标注、TTM ±1% 对账）、SEC EDGAR 适配器（`SEC_USER_AGENT` 环境变量门控、≤8 req/s、共享 CIK、`20-F` IFRS 诚实标注）、Nasdaq 21 天日历、纯标准库 SSGA `.xlsx`/iShares `.csv` 持仓与不支持发行方诚实提示、可选 `TB_ENABLE_YAHOO_ESTIMATES=1`（默认关、严格隔离）、周六 `10:00` 定时器与估值页来源芯片 | `v2.4.3b` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.4-hotfix** | `fix/v2-4-live-hotfix` | **T1** | 线上回归热修：长桥 `--adjust none`、周度刷盘补齐与 `IGV` 诚实说明 | `v2.4.2b` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.4-massive** | `feat/v2-4-massive-source` | **T1** | 免费 Massive（Stocks/FX Basic）+ FRED 宏观日线（`US3M/US10Y/US30Y/WTI`）+ ICE DXY 纯域 6 货币对公式 + 5 桶编排与 `13:15` 午后补拉定时任务 | `v2.4-hotfix` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.5-1** | `perf/v2-5-1-latency-cache` | **T1** | 交互延迟根治：`uvicorn --timeout-keep-alive 75`、`/assets/*` `immutable` 强缓存、路由 chunk 空闲/悬停预热、零新增依赖 `localStorage` 暖快照（`tb:warm-cache:v1` + 单次 `generation` 核对）与 `/api/status` 瘦身 + `GET /api/status/stale` | `v2.4-massive` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.5-2** | `feat/v2-5-2-nav-momentum-hierarchy` | **T2** | 顶栏去数字分组胶囊导航（`index.css` 零改动，保留 `1–6` 热键与 `?` 速查表、窄屏容器查询短标签）+ 动量榜单条吸顶工具栏、7 列精简 / 15 列分组专家视图（`?view=expert`）与 ≥1440px 右侧 40% 停靠 5 段检视面板 | `v2.5-1` | `make check` + `verify-smoke` + 1440/1280/1100 浏览器验收 + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **v2.5-3a** | `feat/v2-5-3a-valuation-dossier-core` | **T1** | 修订 `PRD.md`/`GOVERNANCE.md` 不变量 4 + `tier-map.yaml` T1 覆盖 + Migration #17 `valuation_dossiers` + 纯域 `domain/dossier.py`（`v1.0`）+ `screens/dossier.py` 全套 `GET/PUT/DELETE/validate` HTTP 接口 + 只读 `tb valuation dossier` CLI | `v2.5-2` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.5-3b** | `feat/v2-5-3b-watchlist-symbol-refresh` | **T1** | `POST /api/watchlist` 仅收个股 409 门禁 + `POST /api/data/refresh/symbols` 单/小批量个股补拉（优先 Massive `/v3/reference/tickers/{sym}` 校验，无 Key 时回退 Yahoo） | `v2.5-3a` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行卡** | **已合入 `main`** |
| **v2.5-4** | `feat/v2-5-4-valuation-studio-ui` | **T2** | 页 6 升级：Bear–现价–Bull 实时目标价轨道、四 Tab（研究档案/事实/同业对标/情景草稿）、重定价触发器账本、页内观察池增删与研究归档、动量检视「档案 →」直达 | `v2.5-3b` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |
| **v2.5-5** | `feat/v2-5-5-event-lab-ui` | **T2** | 纯前端事件实验室 `/events`（热键 7）：声明式规则表单、突出独立触发段防过拟合提示的回测记分卡、一键挂出/撤下与总览事件卡跳转 | `v2.5-2` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini 盲审 + `make land` | **已合入 `main`** |

### 3.4 v2.7 阶段 PR 序列注册表（公开仓 `v2.7.0+`）

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v2.7.0** | `feat/v2-7-tb-cli-contract` | **T1** | Producer 侧 `tb` CLI 稳定契约（16 命令 `tb.<cmd>/1` + `stable`/`experimental` 分级 + 46 套 `{code, label}` 枚举 + 离线 `tb schema` + golden fixtures + `CONTRACT_CHANGELOG.md`）+ 方案 A2 干净公仓根基线与零 Bypass `main` Ruleset | `v2.6.0` | `make check` + `verify-smoke` + 异构 Gemini 盲审 + **T1 人工放行** | **已发布 `v2.7.0`** |
| **v2.7-prd** | `docs/v2-7-prd-three-loops` | **T3（PRD 人工审批）** | 升级 `docs/PRD.md` 至 v2.7（明确开源引擎、单一运行库与 3 条 7×24 闭环隔离边界、动量榜冻结瘦身、UI 减法纪律）并同步 `docs/GOVERNANCE.md` 归档基线与零 Bypass PR 合入流 | `v2.7.0` | `make check` + 4 项 CI 全绿 + 人工审阅合入 | **已合入 `main`** |
| **v2.7-p1a** | `feat/v2-7-p1a-overview-fact-header` | **T1** | 总览 3 行纯事实抬头：`domain/risk` 升级独立轮次 + 相对无条件基准超额（T1），前端移除指令型 `保持保守` 与冲突混色标签（T2） | `v2.7-prd` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini 盲审 + **T1 人工放行** | **已合入 `main`** |
| **v2.7-p1b** | `feat/v2-7-p1b-momentum-strip` | **T2** | 动量榜冻结与瘦身：重构为 ≤6 列周度新进/回调候选发现器，v5 专家参数全部下沉 `tb` CLI（`experimental`） | `v2.7-p1a` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini 盲审 + PR CI 全绿 | **已合入 `main`** |
| **v2.7-p1c** | `feat/v2-7-p1c-valuation-inbox` | **T2** | 估值研究台瘦身为按需关注优先级排序的「研究收件箱」（3 条论点 + 目标价轨道 + 触发器 + 版本差异，原始财务与计算器入抽屉） | `v2.7-p1b` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini 盲审 + PR CI 全绿 | **已合入 `main`** |
| **v2.7-p2a** | `feat/v2-7-p2a-events-quant-core` | **T1** | 纯域 `domain/events_validation.py` + `domain/events.py` 专业量化验证协议 v2（聚类独立轮次、状态格子增量基线、5,000–20,000 次 Stars-and-Bars 置换、3 折清洗滚动、留一事件/危机剔除、`±20%` 参数高原、两级 Simes+BH+BB FDR 与封存 OOS）+ 只读 CLI `< 2022-12-01` 防预言机截断 | `v2.7-p1c` | `make check` + `verify-smoke` + 异构 Gemini + 跨家族盲审 + **T1 人工放行** | **已合入 `main`** |
| **v2.7-p2b** | `feat/v2-7-p2b-events-trials-ledger` | **T1** | Migration #18 只增不改 `event_trials` 账本（SQLite 触发器 + SHA-256 哈希链 + 假设族不可变）、`POST/GET /api/events/trials`、`EVENTS_VERSION = "v2.0"`、`/backtest` `< 2022-12-01` 截断、`/publish` 强制匹配 `v2.0` `promotable` 账本（历史 `v1.1` 总览只读保留）、OpenAPI 同步与 `/events` Protocol v2 记分卡及试验账本 UI | `v2.7-p2a` | `make check` + `verify-smoke` + 浏览器验收 + 异构 Gemini + 跨家族盲审 + **T1 人工放行** | **已合入 `main`** |
| **v2.7-verify** | `chore/v2-7-maintain-verify-skill` | **T1** | 同步 `.agents/skills/verify-tradingboard/` 至 v2.7（7 页 SPA、11 GET API、16 `tb` CLI 校验、WAL 联合摘要与 `control_tb.py` 路径/缩写/端口/环境变量全量隔离加固） | `v2.7-p2b` | `make check` + `verify-smoke` + 7 页浏览器实测 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |

### 3.5 v3.0 阶段 PR 序列注册表（4 工作台 + 质量选股器 + 宏观/行业事件底座）

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v3.0-prd** | `docs/v3-0-prd-redesign` | **T3（PRD 人工审批）** | 升级 `docs/PRD.md` 至 v3.0（4 核心工作台、保留清爽浅色视觉、3 层质量选股器、方案 B 私有事件闭环与宏观/行业事件因子底座）并更新本注册表 | `v2.7-verify` | `make check` + 4 项 CI 全绿 + 人工审阅合入 | **已合入 `main`** |
| **v3.0-p1** | `feat/v3-1-data-and-screener-core` | **T1** | 保留 `HY_OAS` 只增不删并新增免费无截断 FRED `AAA10Y`（1986+）与 `BAA_AAA` 信用质量利差 + 免费 Shiller `SPX_CAPE`/`SPX_ERP`（`monthly_next_15th` 点时滞后）入事件目录；纯域板块/行业点时聚合基本面（`SECTOR_PE:*`/`SECTOR_DEBT_EQUITY:*`/`SECTOR_NET_DEBT_EBITDA:*`/`SECTOR_GROSS_MARGIN:*`，≥70% 覆盖门禁 + 幸存者偏差标注）+ `EventSpec.target_symbol`（兼容默认 `SPX` 与 `spec_hash`）；`domain/screener.py` 新增 `require_positive_net_income`、营收增速/毛利率/估值过滤与 7 个点时列字段 | `v3.0-prd` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p2** | `feat/v3-2-four-workbenches-market` | **T2** | 保留清爽浅色设计，顶栏收拢为 4 核心工作台（`市场`/`选股器`/`估值台`/`事件研究`，旧路由自动跳转兼容，根治窄屏重叠）；合并原 1–4 页为 `市场` 工作台（Hero + 4 二级 Tab） | `v3.0-p1` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`** |
| **v3.0-p3** | `feat/v3-3-screener-studio-ui` | **T2** | TV 风格 `选股器` Studio（SP500+科技篮子、4 套量化预设默认拦截亏损/小微市值、多维筛选条、4 组列视图、右侧速览抽屉与 URL 无状态分享） | `v3.0-p2` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`** |
| **v3.0-p4** | `feat/v3-4-events-hub-and-first-mine` | **T2** | 重构 `事件研究` Hub（生效事件雷达 + 目标标的 `SPX`/板块历史触发标点图 & 历次收益回撤明细 + Agent 假设族挖掘收件箱，手写表单入抽屉）；部署后在私有侧跑首批真实 Protocol v2 试验 | `v3.0-p3` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`** |
| **v3.0-p5** | `chore/v3-5-verify-and-gate-tests` | **T1** | 同步 `.agents/skills/verify-tradingboard/` 至 v3.0 4 工作台 + 将 `control_tb.py` 隔离守卫与 `KNOWN_FULL_FLAGS` 漂移校验补入 `backend/tests/test_land_gate.py` | `v3.0-p4` | `make check` + `verify-smoke` + 浏览器实测 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p6** | `chore/v3-6-retire-screener-ui-three-workbenches` | **T1** | 退役 `/screener` Web UI（交接至外部消费工作区），前端收口为 **3 核心工作台**（`市场`/`估值台`/`事件研究`，热键 `1–3`，`/screener` 与 `/momentum` 跳转 `/market`，`⌘K` 个股直达估值台），完整保留后端 `GET /api/screens/momentum` 与 `tb momentum scan` 引擎，并同步 `PRD.md` 与 `verify-tradingboard`（触及 `gate_infra` 与退役测试文件删除，机械归属 T1 人工放行） | `v3.0-p5` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p7** | `perf/v3-7-sec-facts-query-speedup` | **T1** | 零迁移 100% 逐值等价 SEC EDGAR 全底池查询与计算提速：`store.list_financial_facts_for_symbols` 改无序元组游标 + 按需 `concept IN (...)` 下推 SQLite、`share_basis` 单遍扫描与惰性 EPS 索引、`edgar_facts` 按 `(concept, unit)` 预索引与 O(1)/二分日期锚定、`sector_fundamentals` 增量折叠 + 仅尾期资产负债表 + `events` 指纹化有界板块序列缓存、`screener` 跨周无新申报复用已解析 bundle（触及 `domain/` 与 `data/store.py`，机械归属 T1 人工放行） | `v3.0-p6` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p8** | `fix/v3-8-share-basis-cutoff-and-eps-rounding` | **T1** | 修复 `share_basis` 两处误杀：（1）EPS 反向拆股校验纳入 SEC `$0.01` 两位小数舍入界（消除 `NVDA` 10:1 / `MCHP` 2:1 等合法拆股的误报冲突）；（2）引入 `conflict_cutoff_filed` 截止日隔离（仅将 `shares_filed <= conflict_cutoff_filed` 历史区间置 `N/A`，不让 2010–2014 远古 XBRL 千倍笔误传染至后续已校验申报链），同步贯穿 `valuation`、`screener` 与 `sector_fundamentals`（解锁 145/148 只受阻标普股与 10+ 年 `SECTOR_PE:SMH` 历史；触及 `domain/`，机械归属 T1 人工放行） | `v3.0-p7` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p9** | `feat/v3-9-long-history-macro-backfill` | **T1** | 1990+ 零断层宏观/指数历史前置回补（`make backfill-macro-history`：FMP 分段回补 `SPX`/`SPY`/`DJI`/`RUT`/`VIX` + FRED 免费回补 `NDX`/`US10Y`/`US3M`/`US30Y`/`US2Y`/`REAL10Y` + 可选只读 CSV 导入校验 + 日常刷新防误删 pre-2010 日线护栏）、仅限 `events` 历史回测的 `BAA10Y` T+1 因果二态信用回退（2010–2026 与总览实时灯号零改动）、新增 `DOTCOM_2000` 危机窗口，并将事件协议升级为 **`v2.1`**（全链防篡改校验不变，FDR 按版本隔离、OOS peek 与 `spec_hash` 族绑定维持全局防绕过；触及 `domain/`、`data/store.py`、`actions/refresh.py` 与 `verify-tradingboard`，机械归属 T1 人工放行） | `v3.0-p8` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.0-p10** | `feat/v3-10-events-hub-v31-scorecard-confluence` | **T1** | 事件研究工作台 v3.1 全面升级与切换卡顿根治：`EventSpec.category` 固定 6 分类枚举（严格不入 `spec_hash`）与默认视图常驻规则定义卡；`O(N log W)` 滑窗分位 + `O(N)` 回撤/浮盈 + `load_event_inputs` 按需惰性加载 + `/timeline` 与 `/radar` `memo.cached_response` ETag/304 缓存 + 前端零卸载复用的持久化图表与悬停预取；`21/63/126/252` 日大周期统计、MAE/MFE/盈亏比/PF、反过拟合诊断（DSR / Bootstrap 95% CI / `wfe_dev` & 揭封 `wfe_oos` / 不重叠大周期拆解）；双层生效事件雷达（近期生效卡 + 零 OOS 泄露只读灰态观察池）与严格因果 `[t-4, t]` 跨事件正交多支柱共振引擎（触及 `domain/` 与 `verify-tradingboard`，机械归属 T1 人工放行） | `v3.0-p9` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |

### 3.6 v3.1 阶段 PR 序列注册表（核心赛道 v2：双轴分层、防扭曲篮子与 Beta 无关回调选股）

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **TB-S1** | `feat/v3-11-tb-s1-sectors-v2-domain` | **T1** | 核心赛道 v2 纯函数领域层与离线实证核验：新增 `domain/constituent_tier.py`（`tier-v1` 双轴机构分层、单调滞回、金融 SIC 分支、Kleene 三值逻辑、`>=90%` SPX 覆盖门禁、中性「中军」资金锚）、`domain/baskets.py`（`basket-v2` `Capped-CW` 截尾市值加权与 `>=70%` 覆盖分段、横截面 `Median`、有界正向 `hype_share_1w` + 波动率显著性门禁与板块广度）、`domain/resilience.py`（`resilience-v1` 因果 SPX 回调窗口与 126 日活跃冻结、`>=1 ATR` 反弹门禁、Beta 无关 `RR`、谷底后补跌 `broke_after_trough` 与路径 MDD 拦截）；`domain/edgar_facts.py` 增量导出 `operatingIncome`；合成边界单测与 `docs/research/sectors-v2-calibration.md` 两项离线回放报告；同步 `docs/PRD.md`、`docs/GOVERNANCE.md` 与 `docs/modules/sectors.md`（触及 `domain/` 核心公式，机械归属 T1 人工放行） | `v3.0-p10` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **TB-S2** | `feat/v3-12-tb-s2-sectors-v2-universe-flows` | **T1** | 17 行核心赛道宇宙重构（`AIPOWER / CYBERSEC / QUANTUM / ORBITAL / RETAIL` 6+ 字符防冲突代码、拆纯 `SERV`、扩 `AIDC`、补全 `spx_sectors.json` 并保持 `events` SPX 交集纯净、`MOMENTUM_THEMES` 隔离防御 XL、保留退役主题 ETF 历史与事件目录）、SEC EDGAR `dei:EntityCommonStockSharesOutstanding` 封面股本接入（解析层多类股 `(end, accn)` 冲突丢弃防 PK 覆盖）+ `share_basis` 25:1/30:1/40:1/50:1 严 1% 经典拆股支持、`domain/baskets.py:daily_pit_mcap_series` 与 `data/baskets.py` 接入 `basket-v2` `Capped-CW`（整段回退 EW、抽屉消费实权与 `RETAIL` 纯度说明），以及 `actions/refresh.py:daily_flow_plan/daily_flow_symbols()` 分层大单扩围（`DAILY_FLOW_MAX=250` 尾部截断 + 尾部非认证失败 `non_blocking`） | `TB-S1` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **TB-S3** | `feat/v3-13-tb-s3-sectors-v2-api-cli` | **T2** | 向后兼容升级 `GET /api/screens/sectors`、`GET /api/screens/sector` 与 `tb snapshot sectors` 契约（增量输出分层/双线/诊断/回调选股/`large_net_pct_dv`/`flow_coverage`），同步 `openapi.json`、`schema.d.ts` 与下游契约单测 | `TB-S2` | `make check` + `verify-smoke` + 异构盲审 + PR CI 全绿 | **已合入 `main`** |
| **TB-S4** | `feat/v3-14-tb-s4-sectors-v2-ui` | **T2** | 前端 `SectorsPage.tsx`（17 行核心赛道默认主表 + 5 枚胶囊筛选 + `Capped-CW`/`Median` 排序切换与情绪警报）与 `SectorDrawer.tsx`（全列排序 + 分层/中军角标 + 3 视图与隐藏情绪股切换）+ 真机 `verify-tradingboard` 回归 | `TB-S3` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`** |

### 3.7 v3.3 阶段 PR 序列注册表（声明式策略验证引擎、分红全收益与 `target_exposure/1`）

> **热点串行约束**：`db.py` 迁移严格串行（Migration #19 `dividends` 归属 `v3.3-p1b`，Migration #20 `strategies` + `strategy_trials` 归属 `v3.3-p2b`），绝不两路并发改表；`domain/events_validation.py` 抽离必须在 `v3.3-p1a` 独立先行并锁定既有 `event_trials` 哈希与裁决逐字节等价。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v3.3-p0** | `docs/v3-16-strategy-v33-prd` | **T3（PRD 人工审批）** | 修订 `docs/PRD.md`、`docs/GOVERNANCE.md` 并新增 `docs/modules/strategies.md`（含 `target_exposure/1` Draft 2020-12 Schema 草案），确立纯 Python 零 `numpy`、分红事实两段式全收益核算、`verify_core` 共享核、策略验证协议 v1、3 顶栏工作台扩展与 8 切片排期 | `TB-S4` | `make check` + Track C 顾问复核 + 人工审阅批准范围与不做清单 | **已合入 `main`** |
| **v3.3-p1a** | `refactor/v3-17-verify-core-extract` | **T1** | 纯重构从 `domain/events_validation.py` 抽离 46 个纯域共享符号至 `domain/verify_core.py`（规范哈希、`data_fingerprint`、`derive_perm_seed`、embargo、OOS 红线与 182 日复检、两级 Simes+BH+BB FDR、`norm_cdf`/`norm_ppf`、DSR、Bootstrap CI、危机/大周期/高原/WFE 常量与状态类型；零改动 `store.py` 触发器文本，与离散事件耦合的 WF/危机/WFE 及存储层 `strategy_trials` 账本留归 `v3.3-p2b`）；黄金单测先红后抽锁定 `event_trials` 哈希链与裁决逐字节一致（触及 `domain/`，机械归属 T1） | `v3.3-p0` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.3-p1b** | `feat/v3-18-dividends-and-tr-basis` | **T1** | Migration #19 `dividends` + `dividend_coverage` 表（PK `(symbol, ex_date)` 与连续覆盖追踪）、Yahoo `events=div,split` 同请求采集与拆股自愈原子重刷（Massive 拆股自愈原子清空防旧口径污染，不动 `daily_bars` 原始价基准）、纯域 `domain/total_return.py`（第 0 日全现金起步、两段式 `next_open` 收盘漂移持仓隔夜 / `next_close` 1 日滞后、除息调高水位、`US3M` Act/365 债市假期 `<=5d` 定盘计息与 `has_real_open` 门禁）、`^SP500TR` 交叉校验夹具及全局禁用 `adjclose` AST 单测守卫 | `v3.3-p1a` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.3-p2a** | `feat/v3-19-strategy-domain-engine` | **T1** | 纯域 `total_return.advance_session` 单步抽取（零行为变更黄金锁）、`domain/strategy_spec.py`（纯 stdlib `strategy/1` 闭集解析 + 粗网格参数 + 交换律规范哈希 + Merkle `event_ref` 正交门禁）、`domain/strategy_primitives.py`（9 因果前推 TR/原始 ATR 原语 + 10×/随机/未来分红/`t+1` 未来篡改负向与正向对照单测）、`domain/strategy_engine.py`（单引擎 Stage A/B 同权重、双表 Reality Gap 与闭式 `m*`、单腿 `atr_trail` 除息调高水位、组合级单轮峰值 `fixed_dd_stop` 锁定 Stage A） | `v3.3-p1b` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.3-p2b** | `feat/v3-20-strategy-validation-and-ledger` | **T1** | 纯域 `domain/strategy_validation.py`（策略验证协议 v1：服务端派生族、Schmitt 活跃度门禁、暖启动逐资产均值 Benchmark B、Null 1 `math.sumprod` 环形平移 + Null 2 Spell-Shuffle + Null 3 `dip_buy` 投放段重排、`max(p_applicable)` 两级 FDR、Politis–Romano 前缀和自助法 95% CI、Bartlett HAC 夏普/Mertens SE/策略本地 DSR、Stage B 保本摩擦 `>=2.0×`、3 折 Purged WF / 4 窗 LOCO / `±20%` 高原 / 6 窗危机解剖 / Fresh-Tail 非矛盾 OOS）+ Migration #20 `strategies` 与 4 触发器不可篡改 `strategy_trials` 账本（跨表水印复放与四重 409 预检）+ `N=50, T=10k <= 5 min` 性能门禁 | `v3.3-p2a` | `make check` + `verify-smoke` + Track C 顾问复核 + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.3-p3** | `feat/v3-21-strategy-api-cli-contract` | **T1** | `screens/strategies.py`（`GET/POST /api/strategies`、`POST/GET /api/strategies/trials` 四重 409 锁与服务端防篡改统计、`POST /api/strategies/{id}/promote` / `unpublish`、`GET /api/strategies/{id}/signal` 只读连接）、`screens/events.py` + `data/store.py` 跨表双向 OOS 窥探闭环与锁内时间戳、`tb strategy {backtest,signal}` 只读 CLI（`tb.strategy.signal/1` 包裹与 HTTP 逐字节一致的 `target_exposure/1`、`complete=false → sleeve_exposure=null, actionable=false`）、同步 `openapi.json` / `schema.d.ts` / `CONTRACT_CHANGELOG.md`（触及 `data/store.py` 与 `test_downstream_contract.py`，机械归属 T1） | `v3.3-p2b` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |
| **v3.3-p4a** | `feat/v3-22-strategy-ui-tab` | **T2** | React 19 在 `/events?view=strategies` 扩展策略验证子页签（不增第 4 顶层工作台：策略规格卡、Stage A vs B 双曲线与 Reality Gap 瀑布图、Benchmark B 对照、逐轮危机解剖表、晋升审核与试验账本）+ 前端单测与真实浏览器零报错验收 | `v3.3-p3` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`** |
| **v3.3-p4b** | `chore/v3-23-strategy-verify-sync` | **T1** | 同步 `.agents/skills/verify-tradingboard/` 与门控单测覆盖策略验证工作区、`tb strategy {backtest,signal}` 与 `target_exposure/1`（触及 `gate_infra`，永久 T1 人工放行） | `v3.3-p4a` | `make check` + `verify-smoke` + 全量 `verify-tradingboard` + 异构盲审 + **T1 人工放行** | **已合入 `main`** |

### 3.8 v4.0 阶段 PR 序列注册表（AI-Native 架构：数值量化底座、Agent 控制面、纯只读看板与蒙特卡洛，PR #58–#73 · 全部已合入）

> **热点串行约束**：`backend/pyproject.toml` / `uv.lock`（Wave 1A）、`backend/app/cli/` 顶层注册入口（Wave 1B / Wave 4A）、`frontend/` 纯只读重构（Wave 2）与新增 `domain/` 数值模块（Wave 3A–3C）严格按工作树隔离与热点文件锁完成；既有 v3.3 账本耦合纯 Python 模块与 4 触发器迁移脚本保持冻结不变。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v4-0** | `feat/v4-0-p0-valuation-fact-view-and-events-filter` | **T2** | Phase 0 先行切片：客观估值事实体检卡 `ObjectiveFactCheckupCard` 与失败事件默认折叠筛选 | `v3.3-p4b` | `make check` + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #58）** |
| **v4-2** | `refactor/v4-2-readonly-board-ia` | **T2** | **Wave 2（100% 纯只读看板与 4 工作台 IA）**：清除前端全部 15 个 `useMutation` 钩子与表单抽屉（`-3199 LOC`）并新增 `readonlyGuard.test.ts` 静态门禁；估值台常驻零人工客观事实栈；升级 4 顶栏只读工作台（`市场`/`估值事实`/`实战雷达`/`量化验证`）并保留全部旧路由重定向 | `v4-0` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 | **已合入 `main`（PR #60）** |
| **v4-1a** | `feat/v4-1a-prd-and-scipy-deps` | **T1** | **Wave 1A（PRD 与科学计算底座）**：升级 `PRD.md` / `GOVERNANCE.md` / `architecture.md` 至 v4.0 AI-Native；引入 PyPI `numpy>=2.2,<3` + `scipy>=1.15,<2` 与 `uv.lock`；在 systemd 与 CI 固定单线程 BLAS；新增 `test_v4_domain_purity.py` 锁定 v3.3 冻结纯 stdlib 边界及 v4 数值域零 I/O / 零 `adjclose` / 零全局 RNG 门控 | `v4-0` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #59 / 合流 #65）** |
| **v4-1b** | `feat/v4-1b-cli-control-plane-infra` | **T1** | **Wave 1B（CLI 控制面底座与统一写鉴权）**：`tb.error/1` 结构化错误 + 10 语义退出码、向后兼容 Envelope 1.1、`--db`/`--api` 双通道、`tb data {status,stale}`、`tb ledger verify`（双账本哈希链校验，损坏退出码 `21`）、全写接口统一 `TB_WRITE_TOKEN` 鉴权、退役 `watchlist.holding=True` 与清理死代码 `get_deepseek()` | `v4-1a` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #61 / 合流 #65）** |
| **v4-3a** | `feat/v4-3a-quant-math` | **T1** | **Wave 3A（量化数学引擎）**：新增 `domain/quant_math.py`（MinTRL、TUW、Acerbi-Tasche Historical VaR/ES、Newey-West HAC 因子归因 OLS、Volatility Drag、Ledoit-Wolf 收缩协方差、PCA 解释方差与 Meucci 有效独立下注数 $N_{\text{eff}}$、ACF/Ljung-Box/MacKinnon ADF/OU Half-Life、因果 EWMA 与因果 GARCH(1,1) + `10×` 未来篡改测试） | `v4-1a` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #62 / 合流 #65）** |
| **v4-3b** | `feat/v4-3b-regime-stability` | **T1** | **Wave 3B（多波动周期与跨资产稳定矩阵）**：新增 `domain/regime_stability.py`（因果 Low/Normal/High/Crisis 四态波动分层 + 跨资产 ETF 零重调参稳定性矩阵与美股上市跨资产 ETF 宇宙扩充） | `v4-3a` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #63 / 合流 #65）** |
| **v4-3c** | `feat/v4-3c-monte-carlo` | **T1** | **Wave 3C（独立蒙特卡洛模拟引擎）**：新增 `domain/monte_carlo.py`（配对平稳/环形块自助法、因果时滞+摩擦冲击+联合参数扰动、因果波动状态马尔可夫块压力 + GARCH(1,1)-FHS/Student-t 压力；统一 `MonteCarloReport` 分位/尾部/破产概率与扇形图载荷；SHA-256 锁种、局部 `PCG64` 与反 OOS 泄露测试） | `v4-3b` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #64 / 合流 #65）** |
| **v4-4b** | `feat/v4-4b-v4-quant-and-mc-charts` | **T2** | **Wave 4B（纯只读 v4 量化可视化）**：前端上线跨资产 PCA / Ledoit-Wolf 相关矩阵、波动周期热图与蒙特卡洛扇形/尾部风险面板 | `v4-2`, `v4-3c` | `make check` + 浏览器验收 + 异构盲审 | **已合入 `main`（PR #67）** |
| **v4-4a** | `feat/v4-4a-agent-control-plane-and-quant-api` | **T1** | **Wave 4A（全生命周期 Agent 控制面 + Math/Simulate API/CLI）**：补齐 `tb data`/`watchlist`/`events`/`strategies`/`math`/`simulate` 全量双通道控制面、`/api/math`、`/api/simulations`、Migration #21（`simulation_runs` 读回表 + 软归档）、同步 `openapi.json` / `CONTRACT_CHANGELOG.md` 与重写 v4 `tradingboard-operator` Skill | `v4-1b`, `v4-3c` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #69）** |
| **v4-4c** | `fix/v4-4c-causal-vol-pct-units` | **T1** | 修复因果 EWMA/GARCH 波动率重复 `100×` 缩放，统一使用资产原生波动率状态分层 | `v4-4a` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #70）** |
| **v4-5a** | `fix/v4-5a-us3m-daily-bars-loader` | **T1** | 修复 `US3M` 现金利率定盘读取：优先从 `daily_bars` 加载并回退 `series_points` | `v4-4c` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #71）** |
| **v4-5c** | `feat/v4-5c-ui-panels-polish` | **T2** | 4 大只读工作台面板精修与 `19×19` 跨资产热图裁切修复 | `v4-4b`, `v4-5a` | `make check` + 浏览器验收 + 异构盲审 | **已合入 `main`（PR #72）** |
| **v4-5b** | `feat/v4-5b-strategy-v2-rebalance-and-cov` | **T1** | 新增 `strategy/2`（`rebalance_cadence` 调仓周期、`rebalance_band` 漂移容忍带、纯 stdlib 因果 Ledoit-Wolf `cov_vol_target` 协方差目标波定仓）并锁定冻结 `strategy/1` 隔离 | `v4-5a` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #73）** |

### 3.9 v5.0 阶段 PR 序列注册表（Wave A–D 全部已合入 PR #74–#93）

> **Wave D 热点串行约束**：`backend/app/deps.py`、`backend/app/db.py`、`backend/app/screens/{events,strategies,dossier}.py`、`backend/app/cli/`、`openapi.json` 与 `frontend/src/api/schema.d.ts` 均为强串行热点文件，Wave `D1` → `D2` → `D3` → `D4` 须严格遵守 Worktree 隔离与热点串行锁，禁止两路并行改写同一契约链或迁移序号；Wave `D5a`（CLI `--api` 对等）与 `D5b`（后端巨石拆分重构）严格文件隔离，可独立 Worktree 并行推进。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v5-a2** | `fix/v5-a2-benchmark-b-drift-and-math-perf` | **T1** | **Wave A2（规范基准与漂移换手修正）**：MC 与波动率分层统一采用规范 Benchmark B、修正 `strategy/2` `hold_drifted` 换手计算、持久化 Dev MDD / Bench A、全收益扫描与量化 API 缓存 | `v4-5b` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #74）** |
| **v5-a1** | `perf/v5-a1-api-latency-and-memo` | **T2** | **Wave A1（读路径低延迟与细粒度缓存）**：按 Key 细粒度 `memo` 锁、策略/板块/事件批读路径缓存、扩展 `tb warm` 预热与按需跨资产矩阵 | `v4-5b` | `make check` + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #75）** |
| **v5-a3** | `fix/v5-a3-data-hygiene-indexes-and-ci` | **T1** | **Wave A3（数据卫生、索引与并行 CI）**：补齐 36 只跨资产 ETF 覆盖、新增 `tb data unquarantine --heal` 隔离自愈、SEC EDGAR `40-F` 支持、Migration #22 SQLite 复合索引与 `pytest-xdist` 并行 CI | `v5-a2` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #76）** |
| **v5-a3b** | `fix/v5-a3b-ci-worksteal-and-serial-perf-gate` | **T1** | **Wave A3b（CI 并行调度与性能基准隔离）**：CI 启用 `pytest-xdist --dist worksteal` 并独立串行执行 `perf_gate` 墙钟基准 | `v5-a3` | `make check` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #77）** |
| **v5-b3** | `feat/v5-b3-strategy-proto-v1-1-gates` | **T1** | **Wave B3（`strategy-proto-v1.1` G1–G5 精准门禁校准）**：解耦后向预热与前向禁运（G1）、熊市折严格 Pareto 支配（G2）、公共计分窗口分布级参数高原（G3）、跨缺口安全分段 LOCO（G4）、多资产主动轮动带宽（G5）与向后兼容账本 Migration #23 | `v5-a3b` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #78）** |
| **v5-b1** | `feat/v5-b1-tearsheet-comparator-and-mc-wiring` | **T2** | **Wave B1（Tearsheet / Comparator / 无状态回测 API）**：新增 `GET /api/strategies/{id}/tearsheet`、`GET /api/strategies/compare`、`POST /api/strategies/backtest`、摘要/哈希链快路径与 MC 接线 | `v5-a1`, `v5-b3` | `make check` + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #80）** |
| **v5-b2** | `feat/v5-b2-dark-foundation-and-quant-tearsheet` | **T2** | **Wave B2（Obsidian Dark 底座与 `/quant` Tearsheet 重构）**：建立 Obsidian Dark 机构暗色设计系统、同步 `lightweight-charts` v5 图表引擎与 `/quant` 3 窗格 Tearsheet + Leaderboard + Comparator + MC 分布直方图 | `v5-b1` | `make check` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #81）** |
| **v5-b2b** | `fix/v5-b2b-lazy-timeout-and-pulse-polish` | **T2** | **Wave B2b（懒加载测试与 1440px 脉冲条收口）**：冷启动 `React.lazy` 测试 5s 超时保护与消除 1440px 下 `MarketPulseStrip` 14px 裁切 | `v5-b2` | `make check` + 浏览器验收 + PR CI 全绿 | **已合入 `main`（PR #84）** |
| **v5-c1** | `feat/v5-c1-two-plane-macro-and-co-occurrence-api` | **T1** | **Wave C1（双平面宏观雷达与共现 API）**：2 平面 4 支柱宏观雷达、252 日广度历史、多年度宏观图表 API（`/api/screens/macro-charts*`）、事件历史共现 API（`/api/events/{id}/co-occurrence`）与 `quick-fact` API | `v5-b1` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #79）** |
| **v5-c2** | `feat/v5-c2-market-dark-charts-and-36etf` | **T2** | **Wave C2（Obsidian Dark `/market` 与 36-ETF 记分板）**：Obsidian Dark `/market` 4 二级 Tab 指挥台、多年度宏观图表、36-ETF 跨资产记分板与 `/sectors` 动量散点图 | `v5-b2b`, `v5-c1` | `make check` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #83）** |
| **v5-c3** | `feat/v5-c3-quick-drawer-radar-valuation` | **T2** | **Wave C3（全局 `⌘K` QuickFactDrawer、`/radar` 与 `/valuation` 暗色收官）**：全局 `⌘K` `QuickFactDrawer`、`/radar` 60 秒晨间驾驶舱与 Obsidian Dark `/valuation` 全面升级 | `v5-b2b`, `v5-c1` | `make check` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #82）** |
| **v5-c4** | `fix/v5-c4-live-browser-ui-polish` | **T2** | **Wave C4（真机浏览器 UI 精修）**：消除 36-ETF 记分板裁切、`/valuation` 吸顶侧栏与无档案标的零 404 拉取 | `v5-c2`, `v5-c3` | `make check` + 浏览器验收 + PR CI 全绿 | **已合入 `main`（PR #87）** |
| **v5-d0** (`D0`) | `docs/v5-d0-prd-and-governance-sync` | **T3** | **Wave D0（PRD v5.0 与治理注册表对齐）**：升级 `docs/PRD.md` 至 v5.0（正式确立 Obsidian Dark 量化终端、个人风控雷达与简单基准/防御规则证伪定位、Wave A–C 已交付与重塑后 Wave D / 明确不做 / 延后边界）并同步本 PR 注册表 | `v5-c1`, `v5-c2`, `v5-c3` | `make check` + 4 项 CI 全绿 + 人工审阅合入（PRD 变更） | **已合入 `main`（PR #85）** |
| **v5-d1** (`D1`) | `feat/v5-d1-agent-human-auth-isolation` | **T1** | **Wave D1（多 Agent 控制面双密钥物理隔离）**：`deps.py` + `cli/` + `screens/{events,strategies}.py`——`TB_OOS_PEEK_POLICY` 默认改 `human_only`（fail-closed）、`resolve_request_actor()` 缺失默认 `"agent"`；拆分 `TB_AGENT_TOKEN`（`403`/exit `14` 永久拦截 `promote-check`/`publish`/`promote`）与 `TB_HUMAN_TOKEN`（独占 OOS 揭封与晋级，含 `--db` 本地直连模式强制校验，不再信任裸 `--actor human`） | `v5-d0` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #86）** |
| **v5-d2** (`D2`) | `feat/v5-d2-risk-gate-mc-and-worst-dd` | **T1** | **Wave D2（风控数学与最坏情景回撤底线硬接入晋级门控）**：协议升 `strategy-proto-v1.2`（保持 `v1.0`/`v1.1` 旧账本向后兼容），在 `StrategySpec` 增加 `risk_limits.max_tolerable_dd_pct`；`promote-check` 揭封 OOS 前强制核验 Dev `MinTRL`、`regime_stability` 与持久化 Dev `simulation_runs`（`block_bootstrap` + `timing_jitter` + `regime_stress` 2× 危机加权）下 **P95 MaxDD `<= max_tolerable_dd_pct`**（未达标 `409`/exit `12`，不消耗 OOS 查看次数） | `v5-d1` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #89）** |
| **v5-d3** (`D3`) | `feat/v5-d3-simple-cta-buffers-and-starters` | **T1** | **Wave D3（`strategy/3` 低换手原语 + 5+1 经典初始策略模板包）**：新增 `execution.defensive_asset` 避险 ETF 槽、`selection.exit_rank_buffer` 换出排位缓冲、因果宏观序列直连原语（`series_level`/`series_percentile` + `AvailRule`）；落地 `examples/strategies/` 5+1 套经典低自由度公开基准模板（纯公开 JSON，默认绝不自动入库）并产出客观 Dev 实测记录 | `v5-d2` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #90）** |
| **v5-d4** (`D4`) | `feat/v5-d4-dossier-grounding-and-operator-v5` | **T1/T2** | **Wave D4（`dossier/1` 零 LLM 数值/PIT 防幻觉 + `tradingboard-operator` v5 契约）**：新增 `tb valuation dossier verify-grounding` 并在 `PUT /api/valuation/dossiers/{sym}` 服务端同步强校验（`LiveFactsSnapshot` 容差 + `tb_data_hash`、`evidence[*].as_of <= research_as_of` PIT 门禁、非空证据数组、`null` 编造 `422` 拒收），升级 `.agents/skills/tradingboard-operator/SKILL.md` 至 v5 双密钥与轻量化三角色协作契约（触及 `screens/dossier.py` 归属 T1） | `v5-d3` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #88）** |
| **v5-d5a** (`D5a`) | `chore/v5-d5a-cli-api-parity` | **T2（工程维护债）** | **Wave D5a（CLI `--api` 双通道对等补齐）**：补齐其余 15 个 `tb` CLI 命令的 `--api` 远端通道对等与契约回归覆盖（与 D5b 严格文件隔离） | `v5-d3`, `v5-d4` | `make check` + 异构盲审 + PR CI 全绿 | **已合入 `main`（PR #93）** |
| **v5-d5b** (`D5b`) | `refactor/v5-d5b-backend-monolith-split` | **T1（纯重构 · 触及 `domain/`）** | **Wave D5b（后端三大巨石纯行为等价拆分）**：将 `domain/strategy_validation.py`（5,674 行）、`screens/strategies.py`（4,305 行）与 `screens/events.py`（4,595 行）拆分为单职责子模块（每模块 `<= 1,500` 行、零循环依赖、纯 stdlib 域边界不变、100% 向后兼容 Facade 与零字节 OpenAPI 漂移），并同步本 PR 注册表 | `v5-d3`, `v5-d4` | `make check` + `make check-api`（0 diff）+ 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #92）** |

### 3.10 v6.0 `/max` 演进阶段 PR 序列注册表（Wave 0–4）

> **Wave 0–4 热点串行锁与并行隔离约束**：
> - **Wave 0 (`v6-w0`) ∥ Wave 1 (`v6-w1b` / `v6-w1f`)**：严格按目录隔离（`docs/**` vs `backend/**`+`Makefile` vs `frontend/**`），Wave 1 保持零破坏性 `openapi.json` 漂移，允许在独立 Worktree 中安全并行并在合入时串行复跑 `make check`。
> - **热点强串行文件**：`backend/app/db.py` + `backend/app/schema.sql`（Migration #25 归属 `v6-w1b`，基线收口/清理归属 `v6-w3`）、`openapi.json` + `frontend/src/api/schema.d.ts`（`v6-w2` 补 `/api/screens/radar` & `search-index` 后与 `v6-w3` / `v6-w4a` 严格串行）、`backend/app/domain/` 策略验证链（`v6-w1b` 严禁触碰冻结 v3.3 账本模块；`v6-w3` 独占 `strategy-proto-v1.3` 升级）、`scripts/check_bot_pr_guard.py` + `ops/systemd/`（`v6-w4b` 独占且永久 T1 人工放行）。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v6-w0** (`W0`) | `docs/v6-0-max-overhaul-prd` | **T3（PRD 人工审批）** | **Wave 0（PRD v6.0、治理与过时文档清理）**：升级 `docs/PRD.md` 至 v6.0（Refined High-Legibility Obsidian Dark 暗色单主题、两阶段 7×24 策略/事件验证闭环、可复现 Mode B PR 工厂、`strategy-proto-v1.3` 50× NumPy 路线与 Wave 1–4 排期）；同步 `docs/GOVERNANCE.md`（标定 `v5-d5a` PR #93 / `v5-d5b` PR #92 已合入并新增本节 §3.10）与 `docs/architecture.md`；删除退役 `docs/design/v2.4-preview.html` 与 8 份退役 v1/v2 模块文档并收口 `docs/architecture-v2-roadmap.md` 归档重定向 | `v5-d5a`, `v5-d5b` | `make check` + 隐私卫生扫描 + 人工审阅批准 PRD 变更 | **已完成（已合入 `main`，PR #94）** |
| **v6-w1b** (`W1b`) | `feat/v6-w1-backend-bugs-and-speed` | **T1（`db.py` / `domain/` / `Makefile` `gate_infra`）** | **Wave 1 后端（线上缺陷 B1/B3/B5/B6/B7 修复 + SQLite/查询/缓存 10×–550× 提速）**：修复广度 252 日截断（B1）、策略列表跨协议 `latest_trial` 分裂（B3，晋级门控严格锁定当前协议）、`quick-fact` 串行 7× 全估值（B5）、成熟股缺失 EPS 误判 `new`（B6）与板块条一致（B7）；落盘线程局部 SQLite 只读连接池 + `1 GiB` `mmap` + `synchronous=NORMAL` + `PRAGMA optimize`、Migration #25 `financial_facts` `WITHOUT ROWID` + `financial_concepts(concept_id)` 与新鲜库 `schema.sql` 直出、551× `bars_as_of_map`、去 N+1/双读与 `memo` 全覆盖、48× NumPy `stretch_scorecard` 及 `Makefile` 并行单测对齐（零触碰冻结 v3.3 账本模块、零破坏性 OpenAPI 漂移） | `v5-d5a`, `v5-d5b` | `make check` + `verify-smoke` + 前后实测基准 + 异构盲审 + **T1 人工放行** | **已完成（已合入 `main`，PR #94）** |
| **v6-w1f** (`W1f`) | `feat/v6-w1-frontend-bugs-and-cache` | **T2** | **Wave 1 前端（线上缺陷 B1–B5/B7–B8 修复 + 缓存/预取卫生）**：广度 `TimeRange` 同步与 whitespace 对齐（B1）、`minBarSpacing=0.05` 解除 1990–2026 截断（B2）、Leaderboard 跨协议裁决与账本计数（B3）、移除启动 7 路由预取风暴并按激活 Tab 启用查询（B4）、`QuickFactDrawer` 诚实加载/报错态（B5）、RRG 周期一致与 `SectorStrip` 语义对齐（B7）、清理裸技术词与顶栏零重叠（B8），以及 `useGenerationSync` 谓词失效与参数化 `gcTime` 上限（严格 `0 useMutation`） | `v5-d5a`, `v5-d5b` | `make check` + `verify-smoke` + 浏览器验收 + 异构盲审 + PR CI 全绿 | **已完成（已合入 `main`，PR #94）** |
| **v6-w2** (`W2`) | `feat/v6-w2-obsidian-dark-max-ui` | **T2（若删改既有测试文件或触及 `verify-tradingboard` 则机械升 T1）** | **Wave 2（Refined High-Legibility Obsidian Dark `/max` 前端重塑）**：强制全站 `≥12px` 排版底线、4 级明度层级、统一单图表引擎暗色规范与 `≥55%` UI 视觉与胶水代码减法；API 层全量收口至 `openapi-fetch`（清理重复类型与同步 `localStorage` `warmCache` 阻塞）、新增单读接口 `/api/screens/radar` BFF 与 `/api/screens/search-index`、精简无用依赖与 Rollup 分包并提速 Vitest，永久保持 `0 useMutation` | `v6-w0`, `v6-w1b`, `v6-w1f` | `make check` + `verify-tradingboard` + 1440/1280 真机视觉验收 + 异构盲审 | **已完成（已合入 `main`，PR #94）** |
| **v6-w3** (`W3`) | `feat/v6-w3-proto-v1-3-numpy-and-backend-slim` | **T1（触及 `domain/` / `data/` / `db.py` / 协议升级）** | **Wave 3（`strategy-proto-v1.3` 50× NumPy 向量化引擎 + 后端深度减法）**：新增独立协议版本 `strategy-proto-v1.3`（NumPy 原语、不可变 `MarketDataBundle` 跨高原/WF 复用、批量 BLAS/NumPy 匹配零模型与 MC/协方差向量化，冻结并逐字节保持 `v1.0`/`v1.1`/`v1.2` 账本哈希连续）；后端结构减法（Pydantic 自动派生 CLI JSON Schema、收敛 `v5-d5b` 纯转发 Facade 与 `quant_math_api.py` 重复胶水、清理已退役空表/死代码与统一刷新管道、`daily_bars` `WITHOUT ROWID` 收口） | `v6-w1b`, `v6-w2` | `make check` + `verify-smoke` + 10× 未来篡改 & `v1.0`–`v1.2` 哈希连续性回归 + 异构盲审 + **T1 人工放行** | **已完成（已合入 `main`，PR #94）** |
| **v6-w4a** (`W4a`) | `feat/v6-w4a-two-stage-qualify-and-starters-bench` | **T1（触及控制面鉴权与下游契约测试）** | **Wave 4A（Loop (b) 7×24 两阶段策略/事件证伪管道与基准实测）**：交付单命令幂等 `tb strategies qualify` / `tb events qualify`（Stage 1 零账本 `backtest` 预筛防 FDR 爆炸 → Stage 2 配额封顶 `--commit` Dev `explore` + `math` + 3 组 Dev MC `--save` + Role-3 反方证伪输出契约 → Daily Human OOS Review Inbox；严格 `TB_AGENT_TOKEN` 零 OOS 接触、`TB_HUMAN_TOKEN` 人工独占 OOS 揭封）；补齐 6 套 `examples/strategies/` 真实行情 Dev 实测记录与 `tradingboard-operator` Skill 同步 | `v6-w3` | `make check` + `verify-smoke` + 双密钥隔离负向测试 + 异构盲审 + **T1 人工放行** | **已完成（已合入 `main`，PR #94）** |
| **v6-w4b** (`W4b`) | `feat/v6-w4b-mode-b-pr-factory-and-guard-cal` | **T1（触及 `gate_infra` `check_bot_pr_guard.py` 与 `ops/systemd/`，永久 T1 人工放行）** | **Wave 4B（Loop (a) 7×24 可复现 Mode B PR 工厂与守卫校准）**：仓内版本化 `scripts/mode_b_worker.py`、`ops/systemd/tb-agent-pr-worker.{service.tmpl,timer}`、`.github/ISSUE_TEMPLATE/agent_task.yml` 与周度只读技术债候选 Issue 扫描器（Owner 显式 `agent-ok` 放行）；校准 `scripts/check_bot_pr_guard.py` 拆分生产 vs 测试/夹具独立 LOC 口径（排除 `backend/tests/fixtures/**`、适度上调文件上限），**完整保留**隔离 Bot 身份、`agent/**` Ruleset、零 Bypass、`T1`/`domain/**`/`gate_infra`/`docs/PRD.md` 硬锁与反自评升级 | `v6-w0`, `v6-w3` | `make check` + `test_bot_pr_guard.py` 全覆盖 + 异构盲审 + **T1 人工放行** | **已完成（已合入 `main`，PR #94）** |
| **v6.1-w1** (`Track A–E`) | `feat/v6-max-overhaul`（Wave 1 7 路合流） | **T1（触及 `db.py` / `domain/` / `deps.py` / `tier-map.yaml` / `ops/systemd/`）** | **v6.1 Wave 1（安全、War-Room UI、Migration #26 `v1.3`、Mode B 与刷新管道收口）**：Track A（闭合 0-Peek OOS 预言机、`human_only` 拒绝 `TB_WRITE_TOKEN`、扩展 `tier-map.yaml`、加固离线部署/systemd 单元）、Track B1/B2（Obsidian War-Room `/quant` 2×2 矩阵与 MC 工作室、`/radar` 脉冲图、`/market` HUD、`/valuation` 估值河流）、Track C（Migration #26 `strategy-proto-v1.3` 持久化 + `screening_audit` + `splits`、向量化 `timing_jitter` MC 路径与 `terminal_tuw_hist`、惰性 CLI、`qualify --audit-screening`/`--batch` 与加固 Loop (b)）、Track D（Mode B PR 工厂适配器与高信噪比扫描器）、Track E（补齐分红/ETF/FRED/SP500/EDGAR 断层与 `unquarantine` 序列自愈，刷新管道统一至 `actions/pipeline/`） | `v6-w4a`, `v6-w4b` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已完成（已合入 `main`，PR #94）** |
| **v6.1-w2** (`W2-sync`) | `feat/v61-w2-bff-perf-and-sync` | **T1（触及 `screens/`、`data/store.py`、`Makefile`、`verify-tradingboard` 与 `PRD.md`）** | **v6.1 Wave 2（BFF 聚合、冷启动与测试提速、跨轨一致性与契约/文档同步）**：新增 1-trip `GET /api/screens/radar`（严格 `promoted_verified` 与 Dev 截断零 OOS 泄露）与 `GET /api/screens/search-index`（~8–15 KB gz）并接入前端、删除死代码 `warmCache.ts`、`ValuationMultipleHistoryResponse.prices` 驱动真实历史价估值河流、`sectors` 冷启动 `financial_facts` 单次索引扫描、`valuation.read_valuation_facts` `memo` 缓存、`Makefile` 切换 `--dist loadscope` 并纳入 `catchup`/`weekly` systemd 单元，同步 OpenAPI、烟测与 v6.1 文档/Skill | `v6.1-w1` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #94）** |

### 3.11 v7.0 `/max` 演进阶段 PR 序列注册表（War-Room 极简重塑、100× 快照缓存与隔离 AI Desk）

> **v7.0 并行与热点串行约束**：
> - **Phase 1 四路目录严格隔离**（合并至集成支线 `feat/v7-max-warroom-and-ai-desk`，严禁直接改动 `main`）：`v7-w0`（仅 6 份文档与 `tier-map.yaml`）、`v7-w1a`（Migration #27 / 缓存 / `screens/news.py` / `watchlist` / `deploy-linux.sh`）、`v7-w1b`（仅新增纯域 `domain/portfolio_combiner.py` + `domain/radar_synthesis.py`）、`v7-w3`（`sidecar/**` / `scripts/sync_private_bridge.py` / `ops/research/**` / `ops/systemd/**` / `scripts/mode_b_runner.sh`）。
> - **热点强串行文件**：`backend/app/main.py`、`openapi.json`、`frontend/src/api/schema.d.ts` 与 `frontend/**` 由 Phase 2 (`v7-w2`) 在 Phase 1 合流后统一串行接线并重跑完整 `make check` 与 `verify-tradingboard`。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v7-w0** (`W0`) | `docs/v7-0-prd-arch-and-tiermap` | **T1（触及 `gate_infra` `tier-map.yaml`）** | **Wave 0（PRD/架构/治理/运维/Skill v7.0 同步与 `tier-map.yaml` 加固）**：定稿 Core (`:4200`) + Isolated Sidecar AI Desk (`sidecar/` on `:4201`) 双平面、被动结构化新闻/观察池推送边界、Event（风控/抄底预警）vs Strategy（可执行 `target_exposure/1` + `GET /api/strategies/combine` + Phase 2 ML 兼容）、4 工作台 `/max` 极简与 TradingView 互补边界、GCP 四层隔离 CST 排班与单向纯百分比桥；将 `sidecar/**`、`scripts/sync_private_bridge.py`、`backend/app/screens/news.py` 纳入 `tier-map.yaml` `T1`（`ops/research/**` 保留在 `gate_infra`） | `PR #94` | `test_land_gate.py` + `test_bot_pr_guard.py` + 隐私扫描 + **T1 人工放行** | **已合入 `main`（PR #95）** |
| **v7-w1a** (`W1a`) | `feat/v7-w1a-db-cache-news-wl` | **T1（触及 `db.py` / `schema_latest.sql` / `data/store.py` / `screens/news.py` / `deploy-linux.sh`）** | **Wave 1A（Migration #27、100× 持久化快照缓存、被动双通道新闻与 `plan+portfolio` 同步）**：`screen_snapshots` 预压缩快照表、`watchlist` 扩宽至 `plan`/`portfolio` + `watchlist_triggers`、`news_briefs` 与 `NEWS_*` 防篡改触发器；重构 `memo`（512 条 / 256 MiB、去除 `wal_size`/`mtime_ns` 伪失效、预压缩直出、`stale-while-revalidate`）+ 部署后 `tb warm`；落盘 `screens/news.py`、`PUT /api/watchlist/sync`、`tb watchlist sync-tv` 与 65 只自定义赛道成分股核心资金流晋升 | `PR #94` | `make check` + `verify-smoke` + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #95）** |
| **v7-w1b** (`W1b`) | `feat/v7-w1b-domain-combiner-synth` | **T1（触及 `backend/app/domain/**`）** | **Wave 1B（纯域多策略组合合成器与确定性雷达态势引擎）**：零 I/O 新增 `domain/portfolio_combiner.py`（默认 `equal_weight`，可选 `inverse_vol` / 纯 NumPy `erc` 滚动 Ledoit-Wolf 收缩协方差、$N_{\text{eff}}$ 与合并暴露，必带 PIT 截断单测）与 `domain/radar_synthesis.py`（确定性四柱态势裁决 + 风控/抄底预警横幅，严格过 `FORBIDDEN_PROMPT_WORDS`） | `PR #94` | `make check` + `test_v4_domain_purity.py` + PIT 单测 + **T1 人工放行** | **已合入 `main`（PR #95）** |
| **v7-w2** (`W2`) | `feat/v7-w2-warroom-bff-and-ui` | **T1/T2（涉及 OpenAPI 契约与核心屏 BFF）** | **Wave 2（后端路由接线与 4 工作台 `/max` 极简 UI）**：注册 `screens/news.py`、`GET /api/strategies/combine`、`GET /api/screens/research-inbox` 并更新 `openapi.json`/`schema.d.ts`；落地 Market（`VIX vs RV20 (VRP)` / 11-anchor / PCA 1-line / `SPY/QQQ` + Sectors `1M vs 3M + flow` & Breadth extreme ribbon）、Valuation（`plan+portfolio` 0-tab 3-question sheet）、Radar（3-Layer Battle Desk + Sidecar GET/SSE 抽屉）、Quant（3-Swimlane + Equal-Weight Combiner + Ledger Badge Drawer），保持 `0 useMutation` | `v7-w0`, `v7-w1a`, `v7-w1b`, `v7-w3` | `make check` + `verify-tradingboard` + 真机视觉验收 + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #95）** |
| **v7-w3** (`W3`) | `feat/v7-w3-sidecar-and-loops` | **T1（触及 `sidecar/**` / `scripts/sync_private_bridge.py` / `ops/research/**` / `ops/systemd/**`）** | **Wave 3（隔离 DeepSeek Sidecar `:4201`、单向私有桥、Loop (b) R&D Agent 与 GCP 四层零碰撞 systemd）**：交付 `sidecar/`（`server.py` / `context_pack.py` / `holdings_overlay.py` / `deepseek_client.py`）、通用 `scripts/sync_private_bridge.py`、`ops/research/deepseek_research_agent.py` + `loop_b_runner.py` `DEEPSEEK_KEY_FILE` 清洗修复、四层 CST 零碰撞 `systemd` 单元（含 `tb-ai-sidecar`、`02:00` Loop b、`03:30/04:30` Loop a）与 `scripts/mode_b_runner.sh` 瘦身 | `PR #94` | `make check` + 隐私扫描 + 隔离单测 + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #95）** |

### 3.12 v8.0 `/max` 演进阶段 PR 序列注册表（Obsidian Telemetry、五维观察、Active DeepSeek Copilot 与买方研究引擎）

> **v8.0 并行与热点串行约束**：
> - **Wave 1 五路严格文件隔离**（合流至集成支线 `feat/v8-max-obsidian-copilot-analyst`，严禁直接改动 `main`）：
>   1. `v8-w1-docs-tiermap`（仅 5 份核心文档/Skill + `tier-map.yaml`）；
>   2. `v8-w1-domain-dimensions`（仅新增零 I/O 纯域 `backend/app/domain/macro_dimensions.py` 与对应单测）；
>   3. `v8-w1-db-migration28`（独占 `db.py` / `schema_latest.sql` / `store.py` / `actions/watchlist.py` / `domain/dossier.py` / `screens/dossier.py` / `cli/watchlist.py`）；
>   4. `v8-w1-ops-caddy-gmail`（独占 `ops/caddy/**` / `ops/systemd/**` / `scripts/{install-sidecar-linux,deploy-linux}.sh` / `Makefile` / `sidecar/notifier.py`）；
>   5. `v8-w1-fe-obsidian-core`（独占 `index.css` / `Primitives.tsx` / `TelemetryPlate.tsx` / `AiWorkspaceContext.tsx` / `frontend/src/api/sidecar.ts` / `frontend/src/readonlyGuard.test.ts`）。
> - **热点强串行文件**：`backend/app/main.py`、`openapi.json`、`frontend/src/api/schema.d.ts`、`sidecar/server.py` 与 `frontend/src/{App.tsx,pages/**}` 在 Wave 1 合流后于 Wave 2–3 统一串行接线并重跑全量 `make check`、`verify-tradingboard` 与异构盲审。

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v8-w1-docs-tiermap** | `feat/v8-w1-docs-tiermap` | **T1（触及 `gate_infra` `tier-map.yaml`）** | **Wave 1 文档与分级加固**：升级 `PRD.md`、`architecture.md`、`GOVERNANCE.md`、`deployment.md` 与 `tradingboard-operator/SKILL.md` 至 v8.0（3-Tab 导航退役 `/valuation`、Active DeepSeek Command Harness 三环权限、5 大开源观察维度、Migration #28、单口 Caddy `:4200` 拓扑与标准库 SMTP/Gmail 推送）；`tier-map.yaml` 将 `ops/caddy/**`、`scripts/install-sidecar-linux.sh`、`frontend/src/api/sidecar.ts`、`backend/app/actions/watchlist.py` 等纳入 `T1`，并将 `frontend/src/readonlyGuard.test.ts` 锁入永久 `gate_infra` | `PR #95` | `test_land_gate.py` + `test_bot_pr_guard.py` + `SKILL.md` CLI/隐私回归 + **T1 人工放行** | **进行中** |
| **v8-w1-domain-dimensions** | `feat/v8-w1-domain-dimensions` | **T1（触及 `backend/app/domain/**`）** | **Wave 1 五大开源观察维度纯域引擎**：零 I/O 新增 `domain/macro_dimensions.py`（抵押品三态状态机+现金化三信号+金银背离、`vol_term` 2 日 `contango (<0.95)` 滞回门控、`RMP-vs-QE` & Fed Pivot 3 触发器 & 油债/USDJPY160、盘后四栏结构确认、真三态广度含 `RSP/SPY` 与冷却去重、8 维宏观星盘遥测 + PIT 截断与禁词单测） | `PR #95` | `ruff` + `test_style.py` + `test_v8_macro_dimensions.py`（PIT 截断）+ **T1 人工放行** | **进行中** |
| **v8-w1-db-migration28** | `feat/v8-w1-db-migration28` | **T1（触及 `db.py` / `schema_latest.sql` / `store.py` / `actions/watchlist.py` / `screens/dossier.py`）** | **Wave 1 Migration #28、技术触发器与买方审核流底座**：`user_version = 28` 扩展 `watchlist_triggers`（`ma200_pct`/`dd_52w_pct`/`ret_1d_pct` + `PATCH`/batch + `tb watchlist triggers` CLI）、新增 `pinned_portfolio_presets` 与 `sector_playbooks`、扩展 `valuation_dossiers`（`pending_review`/`rejected`/`delta_summary_json`/`critic_json` + `/pending` + `/decide` + `/api/research/playbooks*`） | `PR #95` | `make check` + `test_migrations.py` 等价性 + `test_v8_db_triggers_dossiers.py` + **T1 人工放行** | **进行中** |
| **v8-w1-ops-caddy-gmail** | `feat/v8-w1-ops-caddy-gmail` | **T1（触及 `ops/caddy/**` / `ops/systemd/**` / `scripts/` / `sidecar/**` / `Makefile` `gate_infra`）** | **Wave 1 单口 Caddy 拓扑、Sidecar 运维自动化与开源 SMTP/Gmail 推送**：交付 `ops/caddy/Caddyfile.tmpl`、`tb-caddy-proxy.service.tmpl`、`tb-ai-sidecar.service.tmpl`（修 `UV_CACHE_DIR`）、`scripts/install-sidecar-linux.sh`、`deploy-linux.sh` Caddy/Sidecar 联动、100% 标准库 SMTP/Gmail `sidecar/notifier.py`（脱敏防线 + 24h 去重）与 `tb-daily-digest.{service,timer}` | `PR #95` | `ruff` + `bash -n` + `test_v8_notifier_and_ops.py` + 隐私扫描 + **T1 人工放行** | **进行中** |
| **v8-w1-fe-obsidian-core** | `feat/v8-w1-fe-obsidian-core` | **T1（触及 `frontend/src/api/sidecar.ts` 与 `gate_infra` `frontend/src/readonlyGuard.test.ts`）** | **Wave 1 Obsidian Telemetry 视觉底座与受限 Sidecar 客户端**：`#03050F`/`#0A0D16` 发丝线令牌与 `--text-hero`、`<TelemetryPlate>`、`<AiWorkspaceContext>`、唯一受限 `/ai/*` POST 客户端 `frontend/src/api/sidecar.ts`（含 `<200ms` 精准缓存失效）及加固只读守卫 `readonlyGuard.test.ts` | `PR #95` | `typecheck` + `lint` + `vitest`（含 `warRoomCss` & `readonlyGuard`）+ `build` + **T1 人工放行** | **进行中** |
| **v8-w2-harness-and-bff** | `feat/v8-w2-harness-and-bff` | **T1（触及 `sidecar/**` / 核心屏 BFF / OpenAPI）** | **Wave 2 后端五维接线 & Active DeepSeek Command Harness + Buy-Side Analyst 编排**：接入 `macro_dimensions` / 12W RRG / 真三态广度 / 实时无落库 MC 预览至核心 BFF 并同步 OpenAPI；升级 `sidecar/` 支持 `POST /ai/chat`（SSE）、Ring 0/1 确认卡执行环、双代理买方 Analyst + Bear-Stress Critic 增量重估入 `pending_review` | Wave 1 全部合流 | `make check` + `verify-smoke` + 隔离/Ring-2 阻断测试 + 异构盲审 + **T1 人工放行** | **规划中** |
| **v8-w3-3tab-obsidian-ui** | `feat/v8-w3-3tab-obsidian-ui` | **T1/T2（涉及 3-Tab IA 与 `verify-tradingboard` 同步）** | **Wave 3 3-Tab Obsidian 页面收口与全局 Ticker Inspector**：退役 `/valuation` 顶级 Tab 重定向至 `/radar` + 全局 Ticker Inspector 抽屉（含一屏增量研报审核台）；落地 8 维星盘、宏观叙事时间轴、流动性拓扑流、解耦 12W RRG + `1D/5D` 资金流、广度热浪带与低噪 `/quant`；同步 `verify-tradingboard` 并完成真机盲审 | `v8-w2-harness-and-bff` | `make check` + `verify-tradingboard` + 真机视觉验收 + 异构盲审 + **T1 人工放行** | **已合入 `main`（PR #96）** |

### 3.13 v9.0 `/max` 演进阶段 PR 序列注册表（端到端决策逻辑链、零模糊停靠 Copilot、去 AI 味精密视觉与纯 `%` 持仓重连）

| Slice ID | 分支名 | Tier | 核心交付与模块范围 | 前置依赖 | 审计与放行门控 | 状态 |
| --- | --- | :---: | --- | --- | --- | --- |
| **v9-max-decision-chain-ui** | `feat/v9-max-decision-chain-ui` | **T1（触及 `backend/app/domain/**`、`backend/app/screens/news.py`、`sidecar/**`、`frontend/src/api/sidecar.ts`、`docs/PRD.md`）** | 4-Wave Swarm 收官：① 根治 `53分变红` 与 `70→75` 阈值漂移 + 5Y 里程碑聚类去噪 + 全站术语机构化清洗 + 新闻 `provenance`（事实/归因假设）与 `/market` 宏观催化；② Sidecar 只读纯 `%` `GET /ai/portfolio/summary` + 结构化懒缓存 `GET /ai/morning-brief` + 开源纯净 `ops/{launchd,systemd}/` 同步桥模板；③ 真 GFM 表格 `CopilotMarkdown`（`react-markdown` + `remark-gfm`，零 `rehype-raw`）+ 零模糊停靠右栏 `[Copilot \| 标的检视]` + 去 AI 味炭黑精密视觉（`0 backdrop-blur` / `0 Sparkles` / `0 shadow-[0_0_*]`）+ 导航重排（`/` → Tab 1 `今日决策` → Tab 2 `市场归因` → Tab 3 `量化验证`）；④ Tab 1 原生内嵌 `TodayAiBriefCard` + 异常优先持仓 `%`×自选×待审研报联表，Tab 2 2.5D 八维罗盘 + 默认 `1Y` `SPX` 转折回放 + 3 子 Tab，Tab 3 承接研究候补池与共现矩阵 | `PR #96` | `make check` + `oxlint` + `verify-smoke` + 真机浏览器验收 + 异构 Gemini Hydrogen 盲审 + **T1 人工放行** | **待审计放行** |

---

## 4. 并行开发规则与热点文件串行锁

1. **默认串行，优先用“开发 ∥ 审计”提升吞吐**：
   - 最稳妥、零冲突的常态并行是：**开发切片 N+1 ∥ 异构会话独立盲审切片 N**。
2. **代码并行硬上限**：
   - 同一时间最多 **2 个活跃代码开发分支**。
   - 并行开发**强制使用独立 `git worktree`**（`git worktree add ../tradingboard-wt/<branch> <branch>`），严禁两个 Agent 共用同一工作目录；分支合入后立即 `git worktree remove`，保留分支名。
   - 开启新并行切片前，须先用 `git status` 与 `git worktree list` 核查无遗留脏改或废弃工作树（包含清理已废弃的历史 worktree，避免触及 2 路上限）。
3. **热点文件串行锁（以下文件严禁两路分支同时修改）**：
   - `backend/app/db.py`（`MIGRATIONS` 与 `PRAGMA user_version` 顺序强耦合）与 `backend/app/schema.sql`
   - `backend/app/main.py`、`openapi.json`、`frontend/src/api/schema.d.ts`（OpenAPI 契约链）
   - `backend/app/data/store.py` 公共读写函数签名与表访问契约
   - `backend/app/cli/` 顶层命令注册入口与 `backend/pyproject.toml`
   - 同一个 `backend/app/domain/*.py` 核心模块文件
   - 门控基础设施文件：`tier-map.yaml`、`Makefile`、`scripts/verify-smoke.sh`、`.agents/skills/verify-tradingboard/**`
4. **合入同步规则**：
   - 任何分支合入 `main` 必须采用 `git merge --no-ff`（由 `make land` 或人工放行执行），**禁止对 `main` 执行 squash、rebase、reset 或 force-push**。
   - 若并行开发的两路分支中一路先合入 `main`，另一路必须在合入前同步最新 `main` 并重跑完整 `make check` 与 `verify-tradingboard` 后再送审或合并。

---

## 5. 模型分工、`pstack` 技能铁律与风险分层自治门控

### 5.1 模型执行与异构盲审政策

- **默认执行模型**：日常研发、编码、单测、契约同步与运行态验证统一使用 **Gemini 4 Neon（High/XHigh）**。
- **Claude 禁用铁律**：**严禁在未获人工本轮明确点名的情况下调用任何 Claude 模型（Opus / Sonnet）**参与编码、建议或审计。
- **独立只读盲审（T1 与 T2 均强制要求）**：
  - 使用**全新独立会话 + 异构非 Claude 高推理 Gemini 变体**（`auditor_model != author_model`，例如作者为 `gemini-4-neon-xhigh`，审计用 `gemini-4-hydrogen-xhigh`）。
  - 第一遍**严格盲审**：不喂作者叙事，仅向审计会话提供明确目标、契约/Spec、完整 `git diff` 与实测命令输出；审计方须**独立重跑验证**（`verify_rerun: true`），并清零全部 `Blocker` / `Act On` / `Material`（`open_act_on: 0`）。

### 5.2 全局 `pstack` 技能铁律

- **硬性前置加载**：凡调用任意全局 `pstack` 插件技能（`create-verification-skill`、`maintain-verification-skill`、`interrogate`、`tdd`、`blast-radius`），**必须先加载 `~/.gemini/config/plugins/archer-core/skills/pstack-antigravity/SKILL.md`**，以保证 Antigravity 工具映射、Gemini 模型策略、`.agents/skills/` 路径与 `make land` 门控优先于上游默认配置。
- **确认与预授权边界**：在已获批阶段方案内的工程/验证技能（上述 `pstack` 技能与本地 `verify-tradingboard`）可在对应切片内按需使用；其余新技能或重型多代理编排（`swarm`、`run_workflow`、并行子代理扇出）须先说明用途并获人工明确确认。

### 5.3 风险分层门控与自主 `make land` 保险丝

> **自举期规则**：在 `TB-P0b` 经 T1 人工验收合入 `main` 前，`tier-map.yaml`、`verify-tradingboard` 与 `make land` 尚未安装，**自治合入保持关闭**。

- **机械分级**：由根目录 `tier-map.yaml` 定义路径等级，最终等级 **`final_tier = max(path_tier, author_tier, auditor_tier)`**。门控基础设施自身（`tier-map.yaml`、`Makefile`、`scripts/land.py`、`scripts/check_bot_pr_guard.py`、`scripts/mode_b_*`、`scripts/scan_agent_issues.py`、`ops/research/**`、`scripts/verify-smoke.sh`、`.agents/skills/verify-*/**`、`.github/workflows/**` 与核心门控单测——含 v8.0 新增 **`frontend/src/readonlyGuard.test.ts`**，防止被测试降级例外降为 T2）**永久属于 `gate_infra`（T1 + 人工哈希验收）**——门控永不自批改自己。
- **各 Tier 放行要求**：
  - **T1（高风险：门控与验证基建、`tier-map.yaml`、`verify-tradingboard`、数据源回退/复权/限速、存储迁移、估值/回测/组合/态势/五维核心公式、隐私/安全边界，含 v7.0/v8.0 纳入 `T1` 的 `sidecar/**`、`ops/caddy/**`、`scripts/install-sidecar-linux.sh`、`scripts/sync_private_bridge.py`、`backend/app/domain/**`、`backend/app/actions/watchlist.py`、`backend/app/screens/{dossier,news}.py` 与全站唯一 Sidecar POST 客户端 `frontend/src/api/sidecar.ts`）**：
    - `make check` PASS + `verify-tradingboard` PASS + 异构 Gemini 盲审 PASS（`open_act_on: 0`、`verify_rerun: true`）→ 向人工呈报 **≤15 行放行卡**，必须等人工明确回复 `land <branch> <8位 patch-id>` 后方可执行 `make land` 合入 `main`。
    - *窄幅降级例外*：改动落入 T1 路径但 diff **仅新增/修改测试且零非测试代码改动**的 PR，可降级为 T2。
  - **T2（标准功能、UI 拆分、无状态重构、CLI/接口变更）**：
    - 仅当阶段方案已获批且 `TB-P0b` 门控底座已合入 `main` 后，方可在满足全部机械约束时自动 `make land`：
      1. `make check` 全绿 + 可执行 `verify-tradingboard` 实测全绿；
      2. 审计记录严格绑定 **`git patch-id --verbatim`、`base_sha`、`head_sha`、`tree_sha`、`auditor_model != author_model`、`open_act_on: 0`、`verify_rerun: true`**。
  - **T3（纯文档、注释、非行为性整理）**：
    - 由 `tier-map.yaml` 机械校验仅触及 T3 路径（零测试/门控编辑、零行为变更），且 `make check` PASS 后可自动 `make land`。
- **合并、反自评与自动回滚冻结保险丝**：
  1. **强制合并方式**：一律 `git merge --no-ff`（禁 squash / fast-forward），合入前自动创建可回退标签 `land/pre-<n>`。
  2. **反自评机械升级**：同 PR 若出现测试断言减少、新增 `skip`/`xfail`、删除测试文件或修改 `verify-*` 场景列表，机械强制升级为 **T1 人工放行**。
  3. **Land 后自动冒烟与回滚冻结**：合入 `main` 后立即重跑 `make check`（T2 叠加离线 `make verify-smoke`）；一旦失败自动执行 **`git revert --no-edit -m 1 HEAD`**、写入冻结锁文件停线并通知人工排查，人工解冻前禁止继续自动合入。
  4. **速率上限**：单仓每日最多 **5** 次自主 land，每阶段最多 **10** 次自主 land。

### 5.4 四维独立审计打分卡与证据分级

| 审计维度 | 必查要点 |
| --- | --- |
| **1. Spec 与文档一致性** | 改动严格落在 `docs/PRD.md` 与对应 `docs/modules/<模块>.md` 范围内；无未审批范围扩张；文档、版本号与测试标准答案同步 |
| **2. 代码正确性、边界与契约** | 边界/空输入/异常路径有确定性离线单测；符合 `if/else` 风格门控；无裸异常吞错；`openapi.json` 与 `schema.d.ts` 零漂移；测试不联网不碰本机库 |
| **3. 量化与数据语义防呆** | `domain/` 零 I/O；回测/扫描无未来函数（具备点时截断测试）；缺失不补零、不沿用前值；遵守 ≥95% 广度门禁、GEX 预留槽、ETF 代理命名与无状态估值铁律 |
| **4. 隐私与开源纯净度** | 零个人持仓/IBKR/策略硬编码、零 API Key/账号、零本机用户目录绝对路径、零 `.local/` 或 `data/` 入库 |

- `Blocker` / `Act On` / `Material`：**阻断合入**，必须修复、重跑验证并由审计方复验清零。
- 每次汇报严格区分：静态检查、单测、契约漂移、前端构建、运行态 / `verify-tradingboard`、异构盲审与人工验收，保留 `PASS` / `FAIL` / `PARTIAL` / `NOT RUN` / `PENDING`（仅人工可标人工验收 `PASS`）。

### 5.5 远程代理 / 模式 B 身份隔离与 Bot PR 守卫（`bot-path-guard`）

1. **模式 B（如 `gcp-dev` 等远程代理开发机）身份隔离铁律**：
   - **严禁**任何远程代理/自动化开发节点持有仓库 Owner 个人 PAT、个人主 SSH Key 或任何 Repo `Owner` / `Admin` / `Maintain` 凭据。使用 Owner PAT 会使 GitHub 将代理推送与 PR 识别为人类 Owner/Admin，同时绕过 Repository Ruleset 与 `bot-path-guard` 人类豁免检查。
   - `gcp-dev` 等远程代理节点**必须**仅使用以下两种隔离身份之一：
     1. **优先：专用 GitHub App**（`[bot]` 身份、`type: "Bot"`），仅授予最小仓库权限 `contents: write`、`pull_requests: write`、`issues: read`，**严禁授予 `workflows: write` 或 `administration`**（由 GitHub 平台层直接阻断改写 `.github/workflows/**`）；
     2. **备选：独立机器账号**（独立数字 GitHub User ID ≠ Owner ID），仅授予 `Write` 协作者权限，**严禁 `Admin` / `Maintain`**。
2. **GitHub Repository Ruleset 强制锁定（公仓 `v2.7.0+` 现行生效）**：
   - **`main` 保护（严格零 Bypass）**：禁止直接 push、force-push 与删除 `main`；强制所有改动（含人类 Owner 与机器人）一律经 PR 并在分支与 `main` 同步后通过全部 4 项 GitHub Actions Required Status Checks（`Backend (Lint, Style & Tests)`、`Frontend (Typecheck, Tests & Build)`、`OpenAPI Contract & Privacy Hygiene`、`Bot & Agent PR Guard`），且仅允许 `--no-ff` Merge Commit（关闭 squash/rebase）；任何 Bot / App / 协作者均**绝不加入 Bypass 列表**。
   - **分支推送锁定（仅允许 `agent/**`）**：创建专用 GitHub App 后通过 Ruleset 限制该专用 App / 机器账号**仅允许创建与推送 `agent/**` 分支**，禁止向 `main`、`feat/**`、`fix/**` 等非 `agent/**` 分支推送或向人类已创建的 PR 分支注入提交。
   - **GCP 同机单口 Caddy + 四层资源/权限隔离与零碰撞排班（v8.0）**：在单台 `2 vCPU / 8 GB RAM + 2 GB swap` 云主机上同时运行 Caddy 回环入口（`tb-caddy-proxy` on `:4200`，零凭据）、Core（`:4202`）、Active Sidecar（`:4201` + `tb-daily-digest`）与自动化闭环时，必须按账号权限、内核防火墙、cgroup `MemoryMax`/`CPUQuota`/`Nice` 与错峰窗口实行硬隔离（详见 [`docs/deployment.md`](deployment.md)）：
     1. **`02:00 CST` · Layer 3 Loop (b) DeepSeek Quant R&D**（`tb-research-loop`：`Nice=15`、`CPUQuota=75%`、`MemoryMax=1536M`，仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_KEY_FILE`，Role-3 批判强制剥离 `TB_AGENT_TOKEN`，零 GitHub 写权限、零 `TB_HUMAN_TOKEN`）；
     2. **`03:30 / 04:30 CST` · Layer 4 Loop (a) Mode B PR Worker**（`tb-agent-pr-worker` 运行于无 `sudo` 账号 `tb-agent`，防火墙阻断 `:4200`/`:4201`/`:4202`，`Nice=19`、`CPUQuota=75%`、`MemoryMax=2G`、`PYTEST_ADDOPTS=-n 1`、`TB_MODE_B_DAILY_CAP=2`，仅持最小权限非 Owner GitHub App）；
     3. **`07:00 CST`（及 `08:15 / 13:15 CST` 幂等补拉）· Layer 1 Core Refresh + `screen_snapshots` 预热**（`tradingboard-refresh*`：`tb warm` 持久化预压缩快照）；
     4. **`07:15 CST` · Layer 2 Active Sidecar 晨间简报预热 & 盘前 `12:30 UTC`（`20:30 CST`）Gmail 脱敏摘要**（`tb-ai-sidecar` `:4201` `Nice=5`/`MemoryMax=512M` + `tb-daily-digest.{service,timer}`，仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY` + 可选纯百分比 `TB_PRIVATE_HOLDINGS_FILE` + 标准库 SMTP 凭据）；
     5. **入口层 · `tb-caddy-proxy.service`（`127.0.0.1:4200`）**：`MemoryMax=128M`、零凭据、`auto_https off`，`/ai/*` 无缓冲 SSE 转发 `:4201`、`/*` 转发 Core `:4202`。
   - **单向纯百分比私有同步桥治理（`scripts/sync_private_bridge.py` · T1）**：操作者本机向云端推送数据时强制执行单向剥离——IBKR 快照在本机即剥离全部美元/净值/成本/账号/股数，仅传输纯百分比 `holdings_weights.json` 给 Sidecar `:4201`（Core `:4200` 永不接触）；TradingView `plan`/`portfolio` 清单与 GrokBot 简报/日频指标经 `TB_AGENT_TOKEN` 推送至 Core `:4200` 被动接口并接受服务端 `422` 隐私/禁词/反回填校验。
3. **Fail-Closed CI 守卫（`scripts/check_bot_pr_guard.py`）**：
   - 守卫默认对**所有 PR 强制生效**（fail-closed）；**仅当**同时显式验证通过以下全部条件时才返回 `SKIPPED`：
     - `head` 分支非空且不以 `agent/` 开头；
     - 同仓非 Fork PR（`pull_request.head.repo.full_name == repository.full_name`）；
     - PR 创建者（`pull_request.user`）**与**事件触发者（`sender`）的数字 ID 均命中显式人类 Owner 白名单（默认仅 Owner 数字 ID，拒绝 `bool`/缺失/未知 ID）、`type == "User"` 且登录名非空、不以 `[bot]` 结尾。
   - 所有未豁免 PR 除执行禁用路径（`tier-map.yaml` `gate_infra`/`T1`——含 `sidecar/**`、`ops/caddy/**`、`scripts/install-sidecar-linux.sh`、`scripts/sync_private_bridge.py`、`backend/app/screens/{dossier,news}.py`、`backend/app/actions/watchlist.py`、`frontend/src/api/sidecar.ts`、`frontend/src/readonlyGuard.test.ts`、`ops/research/**`、`backend/app/domain/**`、依赖锁文件、`docs/PRD.md`）、反自评、规模上限（`≤8` 非生成/非夹具文件、`≤200` 生产净增行、`≤400` 测试净增行）与 Owner `agent-ok` Issue 溯源校验外，**同时强制要求 `head` 分支位于 `agent/*`**（与 Ruleset 形成纵深防御）。

---

## 6. 合规开发标准流（每个切片必走）

1. **对齐与立项**：确认切片在注册表中的 ID、Risk Tier、前置依赖与热点锁状态；如涉及新模块或契约变化，先编写或更新 `docs/modules/<模块>.md` 并获确认。
2. **建分支与 TDD 先红**：基于最新全绿 `main` 切 `<type>/tb-p<x>-<short-slug>`，先写确定性基准与边界单测（RED）。
3. **最小实现与自检**：按最小改动实现逻辑（遵守 `if/else` 风格门控与分层依赖方向），跑通全量 `make check` 及 `verify-tradingboard`（涉及 UI/CLI/运行时必须实测）。
4. **盲审与复验**：提交原子本地 commit，填写 [`.github/PULL_REQUEST_TEMPLATE.md`](../.github/PULL_REQUEST_TEMPLATE.md)，交异构非 Claude Gemini 全新只读会话盲审并清零全部 `Blocker` / `Act On` / `Material`。
5. **分级合入**：T1 呈报 `≤15` 行放行卡待人工回复 `land <branch> <patch-id8>` 后执行 `make land`；T2/T3 在门控生效且满足全部机械条件后经 `make land` 合入并验证 land 后冒烟，清理对应 worktree（如有）并更新本注册表状态。
