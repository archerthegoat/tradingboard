# tradingboard PRD（v7.0 · `/max` War-Room & Isolated AI Desk）

## 定位

**100% 开源纯净、AI-Native 的 Refined High-Legibility Obsidian Dark 机构级量化与宏观纯只读可视化终端（`0 useMutation`，永久暗色单主题、无浅色切换）+ 确定性 CLI / HTTP API 控制面 + 物理隔离的 Sidecar AI Desk**：明确定位为**个人中低频风控雷达、客观事实底座与低自由度基准/防御规则及宏观事件数学证伪引擎**——**绝非黑盒机构 ML Alpha 工厂或自动下单平台**。

**双平面物理隔离架构：核心管事实与数值硬门禁，独立 Sidecar 管只读 AI 综合，外部私有工作区管个人账本与执行。**
- **平面 1 · 确定性量化核心（Deterministic Quant Core，`127.0.0.1:4200`）**：
  - **`0 LLM`、`0 个人持仓`、`0 useMutation` Web UI**：后端永不调用 LLM、永不入库个人持仓/成本/股数/券商账号；前端永久保持零写操作、高可读性的 4 大暗色只读工作台与全局 `⌘K` 速览。
  - **AI-Native 确定性控制面（`tb` CLI + HTTP JSON API）**：统一结构化 JSON 信封（含 `tb.error/1` 错误契约与 10 语义退出码）及 `--db` / `--api` 双通道，覆盖数据同步/新鲜度/隔离自愈（`tb data unquarantine --heal`）、TradingView `plan + portfolio` 观察池同步（`tb watchlist sync-tv` / `PUT /api/watchlist/sync`）、客观触发器、被动新闻/事件指标推送（`POST /api/news/{briefs,metrics}`）、市场/宏观/广度/波动/36-ETF/板块/估值/无头选股查询、数值量化诊断（`tb math`）、单命令两阶段策略/事件 Dev 资格核验（`tb strategies qualify` / `tb events qualify`）、多策略组合合成器（`GET /api/strategies/combine`）、不可篡改账本校验（`tb ledger verify`）、蒙特卡洛模拟（`tb simulate`）及只读 `target_exposure/1` 信号读回；实施双密钥物理隔离（`TB_AGENT_TOKEN` 仅限只读、数据/推送写入与 Dev 试算；`TB_HUMAN_TOKEN` 独占 OOS 揭封、`publish` 与 `promote`，且 `TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed）。
  - **单一自托管运行库（gitignored `data/tradingboard.sqlite`，Migration #27 `user_version = 27`）**：承载公开行情/分红事实/宏观/36-ETF/长历史估值/SEC 财报快照（含 `40-F`）、持久化预压缩屏幕快照缓存（`screen_snapshots`）、`plan + portfolio` 观察池与客观指标触发器（`watchlist_triggers`）、结构化催化简报（`news_briefs`）、Day-0 T+1 点时 `NEWS_*` 序列、不可篡改 `event_trials` / `strategy_trials` 试验账本、`screening_audit`、`simulation_runs` 与已发布估值研究档案（`dossier/1`）。
- **平面 2 · 物理隔离 Sidecar AI Desk（`sidecar/`，`127.0.0.1:4201`）**：
  - **严格最小凭据与权限隔离**：独立 ASGI 进程，仅持有 **`TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`（或 `DEEPSEEK_KEY_FILE`）+ 可选只读纯百分比私有权重 JSON（`TB_PRIVATE_HOLDINGS_FILE`）**；**硬拒绝/忽略 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与任何 SQLite 直接写操作**。
  - **纯百分比隐私防线与防提示注入**：`holdings_overlay` 实行 fail-closed 校验，仅接受 `{as_of, cash_weight_pct, positions: [{ticker, asset_class, weight_pct}]}` 有限百分比，任何美元净值、现金余额、股数、成本价、盈亏或账号字段一律拒载；所有外部催化新闻均包裹在显式 `<untrusted_news_data>` 隔离边界内并附确定性 `tb_data_hash` 溯源；全部对外接口均为 **GET 只读 / GET SSE**（`/ai/health`、`/ai/morning-brief`、`/ai/synthesize`、`/ai/research-inbox`），确保前端维持 `0 useMutation` / `0 POST`。
- **三条物理与权限隔离的 7×24 自动化闭环边界**（同机 GCP 四层资源/时段错峰隔离详见 [deployment.md](deployment.md)）：
  1. **Loop (a) 7×24 公仓软件工程 Mode B PR 工厂**：仓内版本化模板（`scripts/mode_b_worker.py`、`ops/systemd/tb-agent-pr-worker.{service.tmpl,timer}`、`.github/ISSUE_TEMPLATE/agent_task.yml`、`scripts/scan_agent_issues.py`）；运行于无 `sudo` 专用账号 `tb-agent`（内核防火墙阻断 `:4200`/`:4201`），仅持专用非 Owner GitHub App（关 `workflows`/`administration`）配合 `agent/**` Ruleset 与 `check_bot_pr_guard.py` 独立生产/测试 LOC 门禁。
  2. **Loop (b) 7×24 外部私有因子/策略研究与两阶段数学证伪闭环**：运行于隔离研究工作区（**零公仓 GitHub 写权限**，仅持 `TB_AGENT_TOKEN` 与隔离 `DEEPSEEK_KEY_FILE`），经 `ops/research/loop_b_runner.py` + `ops/research/deepseek_research_agent.py` 执行 **Stage 1** 零账本 `backtest` 预筛 → **Stage 2** 配额封顶 `tb {strategies,events} qualify --commit`（Dev `explore` + `math` + 3× Dev MC `--save`）→ 零上下文且剥离 `TB_AGENT_TOKEN` 的 **Role-3 证伪批判** → 汇总入 **Daily Human OOS Review Inbox**；OOS 揭封与晋级**必须由人工持 `TB_HUMAN_TOKEN` 显式放行**。
  3. **Loop (c) 外部事件驱动估值研究档案 Worker**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），按新标的 / 触发器命中 / 7 日内财报 / 价格穿越目标 / 超期复核事件驱动，强制通过 `tb valuation dossier validate` 与零 LLM `verify-grounding` 数值/PIT 门禁后写入运行库。

## 核心原则

1. **纯事实输出，零操作指令。** 所有价格、广度、IV/VRP、相对强弱、估值事实、回测、组合合成与蒙特卡洛统计均由核心确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值；仅策略现金端 `US3M` Act/365 计息允许跨美债单休假期沿用最新定盘日 `≤5` 自然日，超限 fail-closed）；看板与确定性态势摘要（`domain/radar_synthesis.py`）严格遵循 `FORBIDDEN_PROMPT_WORDS` 零买卖指令约束，`target_exposure/1` 仅输出面向公共基准的归一化模型暴露 `[0, 1]`（缺失严格 `null`）与原始价客观参考位。
2. **被动新闻推送边界（零内置爬虫、零商业另类数据源）。** 核心 TradingBoard 永久**不内置任何新闻爬虫、社交舆情抓取器或商业另类数据适配器**（同步清除历史未用新闻解析死代码），仅暴露受 **`TB_AGENT_TOKEN`** 保护的被动结构化推送接口供外部个人采集器（如本地 GrokBot / TradingView 单向同步桥 `scripts/sync_private_bridge.py`）写入：
   - **`PUT /api/watchlist/sync`**（及 `tb watchlist sync-tv`）：同步 TradingView `plan + portfolio` 观察池（`portfolio > plan` 优先级、单标的唯一、零持仓/成本字段）并配套 `watchlist_triggers` 客观指标告警；
   - **`POST /api/news/briefs`**（+ `GET /api/news/briefs`）：接收外部结构化宏观/板块/个股催化简报，强校验长度、剥离 HTML/控制字符、仅允许 `https://` 链接、按 `FORBIDDEN_PROMPT_WORDS` / 隐私词 / 本地路径返回 `422` 拒收、`dedup_hash` 幂等去重与 90 天自动过期；
   - **`POST /api/news/metrics`**：写入 **Day-0 T+1 点时 `NEWS_*` 日频计数序列**至 `series_points`，`HTTP 422` 拒绝 `obs_date < today_ny - 3d` 历史回填，并由 SQLite `BEFORE UPDATE` / `BEFORE DELETE` 触发器永久锁定 `>2` 天历史点位防止事后修订偏差。
3. **严格领域分离：Event（风控/抄底预警模式）vs Strategy（可执行模型）与 Phase 2 ML 兼容。**
   - **Event（事件）= 风控 / 抄底预警模式（Risk / Bottom-Fishing Warning Pattern）**：非执行型宏观与结构指引，用于识别系统性风险抬升或极端情绪错杀窗口；仅在 `/radar` Layer 1（态势与预警横幅）和 `/quant` 二级页签展示，不直接输出仓位权重或下单指令。
   - **Strategy（策略）= 可执行模型（Executable Model，`target_exposure/1`）**：输出归一化仓位暴露与目标标的权重；v7.0 交付**多策略组合合成器（`GET /api/strategies/combine`、`domain/portfolio_combiner.py`）**，支持 2–5 个策略在共同交易日上的严格因果合成——**默认等权（`equal_weight`）**，可选反波动率（`inverse_vol`）与等风险贡献（`erc`，纯 NumPy 滚动 Ledoit-Wolf 收缩协方差），输出合成净值/回撤、风险贡献、收缩相关矩阵、$N_{\text{eff}}$ / 分散化比率及合并 `combined_target_exposure` 与 `combined_symbol_weights`。
   - **Phase 2 ML 契约兼容**：未来若引入阶段 2 统计/机器学习模型，其训练与推理严格与确定性核心解耦，仅通过同一份 **`target_exposure/1`** 标准化只读暴露契约接入验证流水线、蒙特卡洛门禁与组合合成器，不破坏核心引擎的确定性与零黑盒 Alpha 工厂边界。
4. **双轨确定性数值引擎与 100× 持久缓存底座。** 既有 `strategy-proto-v1.0..v1.2` 及 `event_trials` 纯 stdlib 账本模块保持冻结以保证历史 SHA-256 哈希链逐字节连续；`strategy-proto-v1.3`（50× NumPy）与 `domain/{portfolio_combiner,radar_synthesis,quant_math,regime_stability,monte_carlo}.py` 共享 `numpy` + `scipy`（单线程 BLAS、`BARE_IF_LIMIT = 0`、零 I/O、零 `adjclose`、零未来函数、AST 禁全局 RNG）。存储层在线程局部只读连接池 + `1 GiB` `mmap` + `WITHOUT ROWID` 基础上，通过 Migration #27 新增 **`screen_snapshots`** 预压缩持久化屏幕快照表，消除 `memo` 的 `wal_size`/`mtime_ns` 伪失效（扩容至 `512 条 / 256 MiB` + 核心命名空间常驻钉固 + `Cache-Control: private, max-age=60, stale-while-revalidate=3600`），并配合部署后自动 `tb warm` 实现重启零冷启动。
5. **AI-Native 双密钥物理隔离、数据诚实与零 Bypass 门控。** `TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed（特权路由硬拒绝 `TB_AGENT_TOKEN` 与废弃 `TB_WRITE_TOKEN`）；SP500 广度强制 **≥95% 覆盖率门禁**（252 日完整历史 + 幸存者偏差标注），板块基本面 **≥70% 覆盖率门禁**，65 只自定义主题/前沿篮子成分股晋升至核心日频 `flow_snapshots` 预算内（长桥资金流诚实标注为**盘中大单/主动流向代理**），SPX GEX 诚实预留，`dossier/1` 强制零 LLM `verify-grounding`；公仓 `main` 维持零 Bypass Ruleset + 4 项 CI + `tier-map.yaml` 全路径分级（含 `sidecar/**`、`scripts/sync_private_bridge.py`、`backend/app/screens/news.py` 归入 `T1`，`ops/research/**` 保留在 `gate_infra`）。

## v7.0 `/max` 4 大纯只读工作台、Sidecar AI Desk 与 TradingView 互补边界

| 工作台 / 平面 | 路由（兼容旧路由） | `/max` 极简重塑与核心能力 | 关键接口 / CLI |
| --- | --- | --- | --- |
| **工作台 1：市场（Market · 只读）** | `/market`（热键 `1`；兼容 `/overview`、`/breadth`、`/volatility`、`/sectors`、`/screener`、`/momentum`） | 宏观与结构极简指挥台：① **宏观 & 波动**：**`VIX vs RV20 (VRP)`** 核心视图 + **11 锚点宏观条** + **PCA 一句话集中度裁决（$N_{\text{eff}}$）** + **`SPY/QQQ` 趋势与关键结构位** + 36-ETF 跨资产记分板；② **板块 & 广度**：**`1M vs 3M + 大单资金流` 主舞台**（65 只自定义赛道篮子核心流向全覆盖）+ **广度极端状态色带（Breadth Extreme Ribbon）**（≥95% 覆盖率与 252 日完整历史） | `GET /api/screens/{market,macro-charts,volatility,breadth,sectors,sector}`、`GET /api/news/briefs`、`POST/GET /api/math/*`、`tb snapshot *`、`tb math *` |
| **工作台 2：估值事实（Valuation · 只读）** | `/valuation`（热键 `2`） | 严格锁定 **`plan + portfolio`** 观察池（`portfolio > plan` 优先级，无持仓/成本列），重塑为 **0-Tab 三问单页估值工作纸（3-Question Sheet）**：① **基本面质量与盈利周期**；② **5 年历史估值分位带与真实价格估值河流（`prices[]`）**；③ **客观触发器（`watchlist_triggers`）、催化简报、正向 FCF Reverse DCF 与 `verify-grounding` 核验 `dossier/1`**；全局 `⌘K` 走 `/api/screens/search-index` | `GET /api/screens/{valuation,quick-fact/{sym},search-index}`、`GET /api/valuation/{history/{sym},dossiers/*}`、`PUT /api/watchlist/sync`、`GET/POST/DELETE /api/watchlist/triggers`、`tb watchlist sync-tv`、`tb valuation *` |
| **工作台 3：实战雷达（Radar · 只读）** | `/radar`（热键 `3`；兼容 `/events` 与 `/events?view=radar`） | **三层晨间作战台（3-Layer Battle Desk，60 秒读完）**：① **Layer 1 态势与预警**：确定性四柱态势裁决（`domain/radar_synthesis.py`）+ **风控/抄底预警事件横幅** + 近 48h 宏观催化简报（`news_briefs`）+ 可选 Sidecar `:4201` 晨间简报与 SSE 追问抽屉；② **Layer 2 可执行暴露**：已晋升策略（`promoted_verified`）实时 `target_exposure/1` 与组合合成暴露 + 90 日信号脉冲（零 OOS 泄露）；③ **Layer 3 观察池告警与研究收件箱**：`plan + portfolio` 触发告警、个股催化与 Loop (b) **Daily Human OOS Review Inbox** | `GET /api/screens/{radar,research-inbox}`、`GET /api/strategies/{combine,{id}/signal}`、`GET /api/news/briefs`、`GET http://127.0.0.1:4201/ai/{health,morning-brief,synthesize,research-inbox}`、`tb events radar`、`tb strategy signal` |
| **工作台 4：量化验证（Quant Lab · 只读）** | `/quant`（热键 `4`；兼容 `/events?view=strategies\|lab\|review\|inbox`） | **三泳道研究流水线 + 等权组合合成器 + 账本徽章抽屉**：主视角呈现 **3-Swimlane 流水线**（`Stage 1 预筛 / screening_audit` → `Stage 2 Dev 资格 + 3× MC + Role-3` → `人工 OOS 揭封 & 已晋升`）、内置**多策略组合合成器**（默认 `Equal-Weight`，可选 `Inv-Vol` / `ERC`、相关性热图与 $N_{\text{eff}}$）、2×2 Tearsheet 与 MC 工作室；不可篡改账本收敛为顶栏**账本状态徽章抽屉（Ledger Badge Drawer）**；**事件验证（风控/抄底预警模式）**归入二级页签 | `/api/strategies/{,combine,trials,backtest,compare,{id}/tearsheet}`、`/api/events*`、`/api/simulations*`、`GET /api/screens/research-inbox`、`tb strategies *`、`tb events *`、`tb simulate *`、`tb ledger verify` |
| **Isolated Sidecar AI Desk（`:4201`）与单向桥** | 独立回环服务 `127.0.0.1:4201`（无独立写库权限） | 读取核心只读 BFF 生成 `<30k` token 接地上下文包（含 `pack_hash` 与 `<untrusted_news_data>` 隔离）+ 可选纯百分比权重叠加层，提供代际缓存晨间综合与 GET-only SSE 追问；配套通用单向桥 `scripts/sync_private_bridge.py` 完成券商快照剥离（纯百分比）、TradingView 名单同步与 GrokBot 简报/指标推送 | `GET /ai/{health,morning-brief,synthesize,research-inbox}`、`scripts/sync_private_bridge.py` |

### TradingBoard 与 TradingView 互补边界

| 维度 | TradingView（交互看图与人工整理） | TradingBoard（确定性量化核、统计证伪与风控雷达） |
| --- | --- | --- |
| **核心分工** | 交互式多周期 K 线、手动画线标注、盘中实时报价与即时价格提醒、人工维护 `plan` 与 `portfolio` 观察清单 | 跨资产宏观/VRP/PCA/广度/大单资金流聚合、点时（PIT）基本面与 5 年估值河流、FDR 防过拟合策略与事件证伪、非高斯蒙特卡洛压力测试、不可篡改账本与 `target_exposure/1` 组合信号 |
| **数据交接** | 导出 `plan` / `portfolio` 清单（TXT/CSV），由 `tb watchlist sync-tv` 或 `scripts/sync_private_bridge.py` 单向同步入 TB | 仅消费去交易所前缀后的代码列表，绝不复刻手画线、K 线指标编辑器或盘中分时盯盘功能 |

## v7.0 `/max` 演进路线（与 [GOVERNANCE.md](GOVERNANCE.md) §3.11 对齐）

- **已完成历史基线（`v2.7`–`v6.1`，PR #58–#94）**：完成 v3.x 公共数据/核心赛道 v2/事件与声明式策略验证引擎、v4.0 AI-Native 控制面/只读 4 工作台/量化数学与蒙特卡洛、v5.0 双密钥物理隔离/MC 回撤门禁/`strategy/3` 与 `verify-grounding`，以及 v6.0/v6.1 Obsidian War-Room、Migration #25/#26 `strategy-proto-v1.3` 50× 向量化持久化、`screening_audit`、1-trip `/api/screens/{radar,search-index}` BFF 与 7×24 两阶段 Loop (a)/(b) 闭环（合流于 PR #94）。
- **v7.0 `/max` War-Room & Isolated AI Desk（Wave 0–3）**：
  - **Wave 0（`v7-w0` · PRD/架构/治理/运维/Skill 对齐与 `tier-map.yaml` 加固）**：定稿双平面（Core `:4200` + Sidecar `:4201`）架构、被动新闻推送边界、Event/Strategy 分离与组合合成器、4 工作台 `/max` 极简化、GCP 四层隔离排班表，并将 `sidecar/**`、`scripts/sync_private_bridge.py`、`backend/app/screens/news.py` 纳入 `tier-map.yaml` `T1`（`ops/research/**` 保持 `gate_infra`）。
  - **Wave 1A（`v7-w1a` · Migration #27、100× 持久化快照缓存、被动双通道新闻与 `plan + portfolio` 同步）**：上线 `screen_snapshots` / `watchlist(plan+portfolio)` / `watchlist_triggers` / `news_briefs` / `NEWS_*` 防篡改触发器；重构 `memo`（512 条 / 256 MiB、移除 `wal_size`/`mtime_ns` 伪失效、预压缩直出、`stale-while-revalidate`）与部署后自动 `tb warm`；落盘 `screens/news.py`、`PUT /api/watchlist/sync`、`tb watchlist sync-tv` 与 65 只自定义赛道成分股核心资金流晋升。
  - **Wave 1B（`v7-w1b` · 纯域多策略组合合成器与确定性雷达态势引擎）**：零 I/O 新增 `domain/portfolio_combiner.py`（默认 Equal-Weight，可选 Inv-Vol / ERC，严格因果滚动 Ledoit-Wolf 收缩协方差与 $N_{\text{eff}}$）及 `domain/radar_synthesis.py`（确定性四柱态势裁决与风控/抄底预警文案，零指令词）。
  - **Wave 2（`v7-w2` · 后端 BFF 接线与 4 工作台 `/max` 极简 UI 重塑）**：挂载 `screens/news.py`、`GET /api/strategies/combine`、`GET /api/screens/research-inbox`；落地 Market（VRP/11-anchor/PCA 1-line/SPY-QQQ + Sectors 1M vs 3M + flow & Breadth extreme ribbon）、Valuation（`plan + portfolio` 0-tab 3-question sheet）、Radar（3-Layer Battle Desk + Sidecar GET/SSE 抽屉）与 Quant（3-Swimlane + Equal-Weight Combiner + Ledger Badge Drawer）。
  - **Wave 3（`v7-w3` · 物理隔离 DeepSeek Sidecar `:4201`、单向私有同步桥与 GCP 四层零碰撞排班）**：交付 `sidecar/`（`server.py` / `deepseek_client.py` / `context_pack.py` / `holdings_overlay.py`）、通用单向桥 `scripts/sync_private_bridge.py`、`ops/research/deepseek_research_agent.py`（生成 + 零上下文 Role-3 批判）+ `loop_b_runner.py` 环境变量清洗修复，以及四层零碰撞 CST `systemd` 模板与 `2 GB swap` 缓冲。

## 全局决定、明确不做与延后边界

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 美股核心底池（SP500 + 科技篮子 ~530 只，65 只自定义赛道成分股纳入核心日频流向）+ 36 只美股上市跨资产公开可交易 ETF 池（策略可晋升宇宙限定公开可交易 ETF `N ≤ 50`）+ 公开宏观/估值/分红/期权 IV/期货/外汇 + 被动推送的结构化 `news_briefs` 与 Day-0 T+1 `NEWS_*` 指标 |
| 架构与视觉节奏 | **Core (`127.0.0.1:4200`, 0 LLM / 0 个人持仓 / 0 `useMutation`) + Isolated Sidecar (`127.0.0.1:4201`, 仅 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY` + 可选纯百分比权重 JSON)**；Refined High-Legibility Obsidian Dark 暗色单主题（`≥12px` 底线）；中低频（日频/周频/月频）；单台 Ubuntu 24.04 LTS（`2 vCPU / 8 GB RAM + 2 GB swap`）四层隔离自托管；历史外部源一律只读（SQLite `mode=ro`） |
| 明确不做（Explicit Non-Goals） | **核心后端 LLM 与数据爬虫**：在 Core `:4200` 内置 LLM 聊天或后台调用 LLM、内置任何新闻/X 爬虫或商业另类数据面板、允许回填历史 `NEWS_*` 指标；**黑盒机构 Alpha 工厂与无约束挖掘**：离线无门禁 ML Alpha 因子工厂、影子纸盘浸泡账本（`strategy_live_snapshots`）、重型 12 维 LLM 评测平台、自由表达式 AST / 遗传编程（GP）无约束自动挖掘、绕过 `TB_HUMAN_TOKEN` 自动晋级事件/策略；**券商执行与美元级个人账户域**：自动下单与订单确认、在 Core `:4200` 或公仓内存储任何美元净值/现金/股数/成本价/券商账号或个人持仓明细、个人仓位纪律/双穿透风控、向公仓提交私有策略/事件或个人观察池种子；**UI 与其他**：浅色主题切换、Web 看板人工写操作表单/按钮、复刻 TradingView 手画线与盘中分时图、主观买点价（`buy_zone`）/资金流估值乘数（`flow_regime_adj`）、加密货币/盘口撮合/日内高频/期权定价回测、每日全量重写估值档案、多用户 SaaS |
| 延后至 Future（Deferred） | **Phase 2 ML 模型接入**（严格通过 `target_exposure/1` 只读信号契约接入验证与组合层，训练/推理与核心引擎物理隔离）、HRP（层次风险平价）组合加权、`selection.leg_trend_windows` |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard`）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构独立盲审与分层放行（`T1` 强制人工哈希签字 `land <branch> <patch-id8>`）。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`、Sidecar 私有 `holdings_weights.json` 与 `*.env`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
