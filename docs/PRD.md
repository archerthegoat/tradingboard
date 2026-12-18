# tradingboard PRD（v8.0 · `/max` Obsidian Telemetry, Active DeepSeek Copilot & Buy-Side Analyst）

## 定位

**100% 开源纯净、AI-Native 的 Obsidian Telemetry 机构级量化与宏观可视化终端（永久深空暗色单主题、`≥12px` 排版底线，Core 侧 `0 useMutation` / `0 /api/*` 浏览器直写）+ 确定性 CLI / HTTP API 控制面 + 物理隔离的 Active DeepSeek Command Harness（`sidecar/`）**：明确定位为**个人中低频风控雷达、客观事实底座、五大开源蒸馏宏观/结构观察引擎、低自由度基准/防御规则与宏观事件数学证伪引擎，以及买方行业/个股增量研究工作台**——**绝非黑盒机构 ML Alpha 工厂或自动下单平台**。

**单口回环 Caddy + 双平面物理隔离架构：核心管事实与数值硬门禁，隔离 Sidecar 管三环受控 AI 编排与脱敏邮件推送，外部私有工作区管个人账本与执行。**
- **单口回环分流入口（`tb-caddy-proxy.service`，`127.0.0.1:4200`）**：轻量 Caddy 仅绑定本机回环（`auto_https off`、零公网端口、零注入鉴权头），将 `/ai/*` 无缓冲 SSE（`flush_interval -1`）反代至 Sidecar `:4201`，将其余 `/*` 反代至 Core `:4202`（未部署 Caddy 时 Core 仍向后兼容直绑 `:4200`）；现有本机单条 `ssh -L 4200` 隧道与 Tailscale 私网 HTTPS 自动贯通全站且零 CORS。
- **平面 1 · 确定性量化核心（Deterministic Quant Core，`127.0.0.1:4202` / 兼容 `:4200`）**：
  - **`0 LLM`、`0 个人持仓`、浏览器侧 `0 useMutation` / `0 /api/*` 写操作**：后端永不调用 LLM、永不入库个人持仓/美元净值/现金/成本/股数/券商账号；浏览器前端绝不直接调用任何 Core `/api/*` 写接口。
  - **AI-Native 确定性控制面（`tb` CLI + HTTP JSON API）**：统一结构化 JSON 信封（含 `tb.error/1` 错误契约与 10 语义退出码）及 `--db` / `--api` 双通道，覆盖数据同步/新鲜度/隔离自愈（`tb data unquarantine --heal`）、TradingView `plan + portfolio` 观察池同步（`tb watchlist sync-tv` / `PUT /api/watchlist/sync`）、基本面+技术面客观触发器（`GET/POST/PATCH/DELETE /api/watchlist/triggers*` 与事务批量写入）、被动新闻/事件指标推送（`POST /api/news/{briefs,metrics}`）、市场/宏观五维观察/广度/波动/36-ETF/板块/无头选股查询、数值量化诊断（`tb math`）、单命令两阶段策略/事件 Dev 资格核验（`tb strategies qualify` / `tb events qualify`）、多策略组合合成器（`GET /api/strategies/combine`）与预设持久化（`pinned_portfolio_presets`）、买方行业框架（`sector_playbooks`）与 `pending_review` 增量研报人工二次审核、不可篡改账本校验（`tb ledger verify`）、蒙特卡洛模拟（`tb simulate`）及只读 `target_exposure/1` 信号读回；实施双密钥物理隔离（`TB_AGENT_TOKEN` 仅限只读、数据/推送写入、Dev 试算与辅助状态写入；`TB_HUMAN_TOKEN` 独占 OOS 揭封、`publish` 与 `promote`，且 `TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed）。
  - **单一自托管运行库（gitignored `data/tradingboard.sqlite`，Migration #28 `user_version = 28`）**：在 Migration #27 全部行情/分红/宏观/36-ETF/EDGAR/持久化 `screen_snapshots`/`news_briefs`/`NEWS_*` 防篡改序列/不可篡改 `event_trials` & `strategy_trials` 账本/`screening_audit`/`simulation_runs` 之上，新增与升级：
    1. 扩展 `watchlist_triggers` 客观技术指标枚举（`ma200_pct`、`dd_52w_pct`、`ret_1d_pct`）并支持 `PATCH /api/watchlist/triggers/{trigger_id}` 与事务批量 `POST /api/watchlist/triggers/batch`（单次上限 30 条）；
    2. 新增 `pinned_portfolio_presets` 表（持久化 `/radar` 监控组合配方：`strategy_ids_json`、`weighting`、`rebalance`、`cov_window`）；
    3. 新增 `sector_playbooks` 表（行业买方研究框架：`primary_multiple`、`secondary_drivers_json`、`peer_symbols_json`、`thesis_md`、`three_proofs_json`、`status IN ('pending_review','active','archived')`）；
    4. 扩展 `valuation_dossiers` 支持 `status IN ('pending_review','active','superseded','archived','rejected')`（严格保持仅对 `WHERE status = 'active'` 生效的部分唯一索引，确保草稿永不覆写现行基准），并新增 `delta_summary_json`、`critic_json`、`trigger_reason`、`reviewed_at`、`review_note` 列支撑一屏二次审核。
- **平面 2 · Active DeepSeek Command Harness（`sidecar/`，`127.0.0.1:4201`）与开源标准 SMTP / Gmail 推送**：
  - **严格最小凭据与物理隔离**：独立 ASGI 进程，**仅持有 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`（或 `DEEPSEEK_KEY_FILE`）+ 可选只读纯百分比私有权重 JSON（`TB_PRIVATE_HOLDINGS_FILE`）+ 可选 SMTP 凭据**；**硬拒绝/忽略 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与任何 SQLite 直接写操作**（启动或发信前检测非法令牌即 fail-closed 阻断）。
  - **前端唯一受限 POST 边界**：全站前端继续强制 **`0 useMutation`** 与 **`0 api.(POST|PUT|DELETE|PATCH)`**；全仓**唯一**获准发起 `POST` 的前端文件为受 `tier-map.yaml` `T1` 与 `gate_infra` `frontend/src/readonlyGuard.test.ts` 双重锁死的 [`frontend/src/api/sidecar.ts`](../frontend/src/api/sidecar.ts)，且仅允许经由 CSRF/Origin 守卫向隔离 Sidecar 发送 **`POST /ai/chat`**（SSE）与 **`POST /ai/actions/{id}/{confirm,cancel}`**（运行时硬断言路径必以 `/ai/` 开头且不含 `..` 或 `/api/`）。
  - **三环权限体系（3 Permission Rings）**：
    - **Ring 0（自动只读与无状态计算/预览）**：AI 可自动调用只读 Core BFF、五维观测读数、无状态 `tb math` 与无落库蒙特卡洛预览（零账本消耗、零库写入），产出带确定性 `tb_data_hash`、`<untrusted_news_data>` 隔离边界的工具轨迹与富卡片；
    - **Ring 1（AI 提案 → 1-Click 人工确认卡 → Sidecar 代理执行 → `<200ms` 缓存失效）**：任何需通过 `TB_AGENT_TOKEN` 写 Core 的动作（增改删 `watchlist_triggers`、同步 `plan/portfolio` 观察池、钉选组合预设、推送催化简报、启动 Dev 试算/资格核验/MC `--save`、提交 `pending_review` 买方研报或审批裁决）均须先生成带 `proposal_id`、`confirm_nonce`、diff 摘要与账本风险提示的 **1-Click Human Confirm Card**；仅在人类显式点击确认后由 `POST /ai/actions/{id}/confirm` 触发 Sidecar 代调 Core API，并在返回 `new_generation` 与 `invalidate_scopes` 后驱动 React Query 在 **`<200ms`** 内精准失效重刷；
    - **Ring 2（物理不可达硬禁区）**：`TB_HUMAN_TOKEN` 独占特权（OOS 揭封 `promote-check`、事件 `publish`、策略 `promote`）、任何本机 shell / `git` / 源码修改、券商下单或交易执行，以及任何原始美元净值/现金余额/股数/成本/账号文件——在 Sidecar 进程与凭据层面**物理不可达**。
  - **开源标准 SMTP / Gmail 晨间摘要与触发告警推送（`sidecar/notifier.py`）**：基于 100% Python 标准库 SMTP（默认 `smtp.gmail.com`，支持 `587` STARTTLS / `465` SSL 与 Gmail App Password via `TB_SMTP_PASSWORD_FILE`），零私有推送厂商锁定；提供 `morning`（盘前高信噪比作战室晨报）与 `alerts`（`notifier_state.json` 24 小时去重实时告警：触发器命中、`State 2` 向心清算预警、新增 `pending_review` 研报）；发信前强制通过硬隐私脱敏校验，严禁包含任何美元金额、账号 ID 或本机路径。
- **三条物理与权限隔离的 7×24 自动化闭环边界**（同机 GCP 四层资源/时段错峰隔离详见 [deployment.md](deployment.md)）：
  1. **Loop (a) 7×24 公仓软件工程 Mode B PR 工厂**：仓内版本化模板运行于无 `sudo` 专用账号 `tb-agent`（内核防火墙阻断 `:4200`/`:4201`/`:4202`），仅持专用非 Owner GitHub App（关 `workflows`/`administration`）配合 `agent/**` Ruleset 与 `check_bot_pr_guard.py` 独立生产/测试 LOC 门禁。
  2. **Loop (b) 7×24 外部私有因子/策略研究与两阶段数学证伪闭环**：运行于隔离研究工作区（零公仓 GitHub 写权限，仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_KEY_FILE`），经 Stage 1 零账本预筛 → Stage 2 配额封顶 `qualify --commit` → 剥离 `TB_AGENT_TOKEN` 的零上下文 Role-3 证伪批判 → 汇总入 Daily Human OOS Review Inbox；OOS 揭封与晋级必须由人工持 `TB_HUMAN_TOKEN` 显式放行。
  3. **Loop (c) 自主买方行业/个股研究与事件驱动增量重估闭环**：围绕 `sector_playbooks` + 双代理（买方 **Analyst** + 零上下文隔离 **Bear-Stress Critic**）+ 强制 Core 零 LLM `verify-grounding` 门禁，对新财报/EPS 修正/高重要度催化/价格偏离/超期标的产出结构化 Delta 重估并落库为 `pending_review`，等待人类一屏二次审核后方能晋升 `active`。

## 核心原则

1. **纯事实输出，零操作指令。** 所有价格、五维观察状态、广度、IV/VRP、相对强弱、估值事实、回测、组合合成与蒙特卡洛统计均由核心确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值；仅策略现金端 `US3M` Act/365 计息允许跨美债单休假期沿用最新定盘日 `≤5` 自然日，超限 fail-closed）；看板、纯域中文判词（`domain/radar_synthesis.py`、`domain/macro_dimensions.py`）与邮件摘要严格遵守 `FORBIDDEN_PROMPT_WORDS` 零买卖指令与零个人仓位门槛约束，`target_exposure/1` 仅输出面向公共基准的归一化模型暴露 `[0, 1]`（缺失严格 `null`）与原始价客观参考位。
2. **五大开源蒸馏观察维度（`backend/app/domain/macro_dimensions.py`，100% 公开客观信号，零个人仓位/金额阈值）。**
   1. **维度 1 · 抵押品三态状态机（Collateral 3-State Machine）+ 现金化三信号 + 金银背离**：
      - 严格因果识别三大状态：**`State 1 Normal Hedge`**（常态对冲：债/金维持避险属性或市场平稳）、**`State 2 Centripetal Liquidation`**（向心清算：`DXY↑ + US10Y↑ + EQ↓ + GOLD↓` 同步触发，或股跌伴随 `Corr(GLD/TLT, SPY) > 0` 与美债抛售导致传统对冲失效）、**`State 3 Macro Washout`**（宏观出清：`VIX >= 30` 且 `HY_OAS >= 5.0%` 下美债对冲恢复 `Corr(TLT, SPY) < -0.1`）；
      - 同步计算**现金化三信号（cashification 3 signals）**（30Y 收益率停滞反转、金银随权益同步急跌、WTI 原油钝化）与**金银背离（gold/silver decoupling）**（`GLD 5D% − SLV 5D%`）。
   2. **维度 2 · `vol_term` 连续 2 日 `contango (<0.95)` 滞回门控（Hysteresis Gate）**：
      - 严格因果逐日追踪 `VIX / VIX3M`：一旦出现 `backwardation (> 1.0)` 即激活节流警戒态，经过 `flat (0.95..1.0)` 期间维持不解锁；仅当连续出现 2 个交易日 `contango (< 0.95)` 完成 **`0/2` → `1/2` → `2/2`** 计数后方可解除节流（缺失日显式标记，绝不顺延补数）。
   3. **维度 3 · `RMP-vs-QE` 短长端曲线检验 + 美联储转向 3 触发器 + 油债增长切换 + `USD/JPY 160` 套息监测**：
      - 依据 `US3M` vs `US10Y` 21 日变动区分短期尾部流动性托底（`rmp_tail_insurance`）与久期宽松（`duration_easing`），并基于 `US2Y/US10Y` 明确定性曲线形态（`inverted` / `bull_steepener` / `bear_steepener` / `bull_flattener` / `bear_flattener`）；
      - 独立追踪 3 项客观 **Fed Pivot 触发器**（`Claims > 240k`、`2s10s < 0`、`SPX < prior swing low`）及触发计数（`0..3`）；
      - 监测**油稳债跌（oil-firm / UST-down）增长切换信号**与 **`USD/JPY 160`**（及急升值平仓波动）套息交易警戒。
   4. **维度 4 · 盘后四栏结构确认 + 真三态广度 + 解耦可回放 12W RRG 与 `1D/5D` 板块资金流**：
      - **盘后四栏结构确认（Post-Close 4-Column Structure Confirmation）**：客观检验 ① `QQQ/SPY` 相对领涨领导力、② 宽基 ETF 日度盘中大单净流代理、③ `XL` 11 板块广度、④ 日线/周线 `20EMA` 站稳状态，给出 `institutional_confirmed` / `mixed_rebound` / `weak_bounce_unconfirmed` 客观分类；
      - **真三态广度（True 3-State Breadth）**：在 ≥95% 成分覆盖与 252 日历史门禁下，因果划分为 **`structural_narrowing`**（高点附近 `50MA%` 深度回落并叠加 `RSP/SPY` 弱势确认 + 冷却期去重消除刷屏误报）、**`breadth_thrust`**（20 日内现 `<25%` 冰点后 `20EMA% >= 80%` 推力确认）、**`capitulation_washout`**（`20EMA% < 20%` 且 `50MA% < 25%` 恐慌冰点出清），将无前置冰点的单纯超买中性标注为 `short_term_crowded`；
      - **解耦可回放 12W RRG 与 `1D/5D` 板块资金流**：恢复 JdK RRG 为默认主轮动视图并扩展至 **12 周可回放星轨**，将 `1M vs 3M` 动量快照作为独立切换视角，并彻底解耦独立 **`1D` vs `5D` 板块资金流对比面板**（诚实标注盘中大单代理口径与覆盖门禁）。
   5. **维度 5 · 自主买方行业/个股研究与增量重估引擎（Autonomous Buy-Side Sector/Ticker Research & Incremental Re-Valuation Engine）**：
      - 以 **`sector_playbooks`** 统一行业估值主锚与核心驱动；以双代理隔离模式（买方 **Analyst** + 零上下文隔离 **Bear-Stress Critic**）生成/更新研究档案并强制通过 Core 零 LLM **`verify-grounding`**（容差、`tb_data_hash`、PIT `<= research_as_of`、禁编造 `null`）；
      - 当财报披露、EPS 显著修正、高重要度催化、现价大幅偏离原基准或到达复核期时，仅执行**事件驱动增量重估（Delta Re-Valuation）**并落库为 **`pending_review`**（含 `delta_summary_json` 与 `critic_json`，绝不覆盖现行 `active` 基准），由人类在一屏审核卡中决定采纳（`approve`）、打回重算（`reject`）或维持原版忽略噪音（`ignore`）。
3. **被动新闻推送边界（零内置爬虫、零商业另类数据源）。** Core 永久不内置新闻/社交爬虫，仅暴露受 `TB_AGENT_TOKEN` 保护的 `PUT /api/watchlist/sync`、`POST/GET /api/news/briefs`、`POST /api/news/metrics`（Day-0 T+1 PIT `NEWS_*` 防回填与 SQLite `>2d` 不可变触发器）。
4. **严格领域分离：Event（风控/抄底预警模式）vs Strategy（可执行模型 `target_exposure/1`）与 Phase 2 ML 兼容。** Event 仅提供非执行型风险/错杀指引；Strategy 输出归一化暴露并接入多策略组合合成器（`GET /api/strategies/combine`，默认 `equal_weight`，可选 `inverse_vol` / `erc`，配方可经 `pinned_portfolio_presets` 钉选至 `/radar`）；未来 Phase 2 ML 模型严格隔离于 Core 外，仅通过同一份 `target_exposure/1` 只读契约接入。
5. **双轨确定性数值引擎、100× 持久缓存与零 Bypass 门控。** 冻结 `strategy-proto-v1.0..v1.2` 与 `event_trials` 纯 stdlib 账本哈希链；`strategy-proto-v1.3`（50× NumPy）与 `domain/{macro_dimensions,portfolio_combiner,radar_synthesis,quant_math,regime_stability,monte_carlo}.py` 统一单线程 BLAS、零 I/O、零 `adjclose`、零全局 RNG、`BARE_IF_LIMIT = 0`；保留 L1 `memo` + L2 `screen_snapshots` + `tb warm` 零冷启动架构；`tier-map.yaml` 将 `sidecar/**`、`ops/caddy/**`、`scripts/install-sidecar-linux.sh`、`backend/app/domain/**`、`backend/app/actions/watchlist.py`、`backend/app/screens/dossier.py`、`frontend/src/api/sidecar.ts` 纳入 `T1`，并将 `frontend/src/readonlyGuard.test.ts` 纳入永久 `gate_infra`（防测试降级绕过）。

## v8.0 `/max` 3-Tab 核心导航、全局 Ticker Inspector 与 TradingView 互补边界

> **v8.0 导航收口决定**：原独立顶级工作台 `/valuation` **正式退役**，访问 `/valuation` 或 `/valuation/:symbol` 自动重定向至 `/radar` 并按需唤起 **全局 Ticker Inspector 抽屉**，全站聚焦 **3 大核心顶级 Tab**（热键 `1`–`3`），搭配 Obsidian Telemetry 深空视觉体系（`#03050F` 画布 / `#0A0D16` 发丝线板面、`--text-hero`、克制 Glow、零盒套盒）与统一 `<TelemetryPlate>`（1 句动态人话判词 + `? 怎么看` + `✦ AI 解读此图`）。

| 核心工作台 / 平面 | 路由（兼容旧路由） | v8.0 `/max` 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- | --- |
| **Tab 1：市场（Market）** | `/market`（热键 `1`；兼容 `/overview`、`/breadth`、`/volatility`、`/sectors`、`/screener`、`/momentum`） | 宏观与结构遥测指挥台：① **宏观 & 流动性**：8 维宏观遥测星盘（Octant）+ 宏观周期叙事时间轴 + 流动性传导拓扑流 + **抵押品三态 / `vol_term` 2日门控 / `RMP-vs-QE` & Fed Pivot / 盘后四栏确认** + `VIX vs RV20 (VRP)` + 36-ETF 跨资产记分板；② **板块 & 广度**：**解耦可回放 12W RRG** 主舞台 + **独立 `1D/5D` 板块资金流对比面板** + **真三态广度热浪带与三环倒带**（≥95% 覆盖率与 252 日历史） | `GET /api/screens/{market,macro-charts,volatility,breadth,sectors,sector}`、`GET /api/news/briefs`、`POST/GET /api/math/*`、`tb snapshot *`、`tb math *` |
| **Tab 2：实战雷达（Radar）** | `/radar`（热键 `2`；兼容 `/events`、`/events?view=radar` 与退役顶级路由 **`/valuation`** 重定向） | 60 秒晨间作战台 + 买方待审中枢：① 确定性态势裁决 + 抵押品三态 / `vol_term` 门控 / 盘后四栏 + 风控预警事件 + 48h 催化简报；② 已晋升策略 `target_exposure/1` 与已钉选组合预设（`pinned_portfolio_presets`）；③ `plan + portfolio` 基本面/技术面触发告警（`watchlist_triggers`）、Loop (b) Daily Human OOS Review Inbox 与 **AI 待审研报 / 增量重估队列（`Pending Review`）** | `GET /api/screens/{radar,research-inbox}`、`GET /api/strategies/{combine,{id}/signal}`、`GET /api/watchlist/triggers`、`GET /api/valuation/dossiers/pending`、`POST /api/valuation/dossiers/{sym}/decide`、`GET /api/research/playbooks` |
| **Tab 3：量化验证（Quant Lab）** | `/quant`（热键 `3`；兼容 `/events?view=strategies\|lab\|review\|inbox`） | 三层渐进披露低噪验证室：人话体检结论卡 → 单主角活图（净值+仓位 / 标的+条件双联 / **真实 25 条可交互蒙特卡洛路径与无落库实时预览**）→ 折叠专家审计区（3-Swimlane 流水线、多策略组合合成器 Equal-Weight/Inv-Vol/ERC、顶栏账本徽章抽屉、事件预警二级页签） | `/api/strategies/{,combine,trials,backtest,compare,{id}/tearsheet}`、`/api/events*`、`/api/simulations*`、`tb strategies *`、`tb events *`、`tb simulate *`、`tb ledger verify` |
| **全局 Ticker Inspector 抽屉 + AI 买方研报台** | 全局 `⌘K` / 任意代码点击 / `/valuation/:symbol` 自动拉起 | 彻底替代原独立 `/valuation` 页签：5 年历史估值分位带与真实价格河流（`prices[]`）+ 近 4 季财务质检 + 基本面/技术面客观触发器（`watchlist_triggers`）+ 行业框架（`sector_playbooks`）+ **AI 公允区间与 `pending_review` 增量重估一屏审核台**（`verify-grounding` 绿标 + Critic 质疑点） | `GET /api/screens/{valuation,quick-fact/{sym},search-index}`、`GET /api/valuation/{history/{sym},dossiers/*}`、`PUT /api/watchlist/sync`、`PATCH /api/watchlist/triggers/{id}`、`POST /api/watchlist/triggers/batch` |
| **Active DeepSeek Command Harness（`:4201`，经 Caddy `:4200/ai/*`）** | 独立回环 `127.0.0.1:4201` + `sidecar/notifier.py` | 实时注入页面/图表/代码上下文（`<AiWorkspaceContext>` + `<TelemetryPlate>`），经 Ring 0 只读工具环与 Ring 1 1-Click 人工确认卡驱动 `<200ms` 精准刷屏；编排买方 Analyst + Bear-Stress Critic 增量重估；提供标准库 SMTP / Gmail 晨报与 24h 去重告警推送 | `GET /ai/{health,morning-brief,synthesize,research-inbox,jobs/{id}}`、`POST /ai/chat`（SSE）、`POST /ai/actions/{id}/{confirm,cancel}`、`python -m sidecar.notifier` |

### TradingBoard 与 TradingView 互补边界

| 维度 | TradingView（交互看图与人工整理） | TradingBoard（确定性量化核、五维宏观观察、买方研报与统计证伪） |
| --- | --- | --- |
| **核心分工** | 交互式多周期 K 线、手动画线标注、盘中实时报价与即时价格提醒、人工维护 `plan` 与 `portfolio` 观察清单 | 五大开源宏观/结构观察维度、跨资产 VRP/PCA/真三态广度/12W RRG/`1D-5D` 大单流聚合、PIT 5 年估值河流与买方增量重估审核、FDR 防过拟合策略与事件证伪、非高斯蒙特卡洛压力测试、不可篡改账本与 `target_exposure/1` 组合信号 |
| **数据交接** | 导出 `plan` / `portfolio` 清单（TXT/CSV），由 `tb watchlist sync-tv` 或 `scripts/sync_private_bridge.py` 单向同步入 TB | 仅消费去交易所前缀后的代码列表，绝不复刻手画线、K 线指标编辑器或盘中分时盯盘功能 |

## v8.0 `/max` 演进路线（与 [GOVERNANCE.md](GOVERNANCE.md) §3.12 对齐）

- **已完成历史基线（`v2.7`–`v7.0`，PR #58–#95）**：完整交付 v3.x 公共数据/核心赛道 v2/事件与策略验证引擎、v4.0 AI-Native 控制面与量化数学/蒙特卡洛、v5.0 双密钥物理隔离与 `verify-grounding`、v6.0/v6.1 `strategy-proto-v1.3` 与 1-trip BFF，以及 v7.0 Migration #27 持久缓存、被动双通道新闻、多策略组合合成器与隔离 Sidecar AI Desk（合流于 PR #95）。
- **v8.0 `/max` Obsidian Telemetry, Active DeepSeek Copilot & Buy-Side Analyst（Wave 1–3）**：
  - **Wave 1（五路严格目录隔离底座）**：
    - `v8-w1-docs-tiermap`：升级 PRD / 架构 / 治理 / 部署 / `tradingboard-operator` Skill 至 v8.0，加固 `tier-map.yaml`（`T1` 覆盖 `sidecar/**`、`ops/caddy/**`、`scripts/install-sidecar-linux.sh`、`backend/app/domain/**`、`backend/app/actions/watchlist.py`、`backend/app/screens/dossier.py`、`frontend/src/api/sidecar.ts`；`gate_infra` 锁死 `frontend/src/readonlyGuard.test.ts`）。
    - `v8-w1-domain-dimensions`：零 I/O 纯域新增 `backend/app/domain/macro_dimensions.py`（抵押品三态状态机、`vol_term` 2 日滞回门控、`RMP-vs-QE` & Fed Pivot 3 触发器 & 油债/USDJPY160、盘后四栏结构确认、真三态广度与 8 维宏观星盘遥测 + PIT 截断与零禁词单测）。
    - `v8-w1-db-migration28`：Migration #28（`user_version = 28`）与 `schema_latest.sql` 等价升级（技术面 `watchlist_triggers` + `PATCH`/batch、`pinned_portfolio_presets`、`sector_playbooks`、`valuation_dossiers` `pending_review`/`rejected`/`delta_summary_json`/`critic_json` 与 `/pending`、`/decide`、`/api/research/playbooks*` 接口及 `tb watchlist triggers` CLI）。
    - `v8-w1-ops-caddy-gmail`：单口回环 Caddy 拓扑（`ops/caddy/Caddyfile.tmpl` + `tb-caddy-proxy.service.tmpl`）、`tb-ai-sidecar.service.tmpl` `UV_CACHE_DIR` 修复、幂等 `scripts/install-sidecar-linux.sh`、`deploy-linux.sh` Sidecar/Caddy 联动探活、标准库 SMTP/Gmail `sidecar/notifier.py` 与 `tb-daily-digest.{service,timer}`。
    - `v8-w1-fe-obsidian-core`：Obsidian Telemetry 深空视觉系统（`#03050F`/`#0A0D16`、`--text-hero`）、`<TelemetryPlate>`、`<AiWorkspaceContext>`、唯一受限 Sidecar 客户端 `frontend/src/api/sidecar.ts` 与加固版 `frontend/src/readonlyGuard.test.ts`。
  - **Wave 2–3（后端屏幕接线、Active Harness & Analyst 编排、3-Tab 页面收口与全链路盲审）**：完成后端屏幕路由与 OpenAPI 同步、Sidecar Active Command Harness（Ring 0/1、`POST /ai/chat` & `/ai/actions/{id}/{confirm,cancel}`、Analyst + Bear-Stress Critic 增量重估编排）、前端 3-Tab 核心导航（退役 `/valuation` 重定向至 `/radar` + 全局 Ticker Inspector + 叙事时间轴/星盘/12W RRG/广度热浪带/低噪 `/quant`），并经 `make check`、`verify-tradingboard` 与异构盲审后合入。

## 全局决定、明确不做与延后边界

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 美股核心底池（SP500 + 科技篮子 ~530 只，65 只自定义赛道成分股纳入核心日频流向）+ 36 只美股上市跨资产公开可交易 ETF 池（策略可晋升宇宙限定公开可交易 ETF `N ≤ 50`）+ 公开宏观/估值/分红/期权 IV/期货/外汇 + 被动推送的结构化 `news_briefs` 与 Day-0 T+1 `NEWS_*` 指标 |
| 架构与视觉节奏 | **Single-Port Loopback Caddy (`127.0.0.1:4200`) → Core (`127.0.0.1:4202`, 0 LLM / 0 个人持仓 / 0 浏览器 `/api/*` 写) + Active Sidecar (`127.0.0.1:4201`, Ring 0/1 仅 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY` + 可选纯百分比权重 JSON + 标准库 SMTP/Gmail 脱敏推送)**；Obsidian Telemetry 深空暗色单主题（`≥12px` 底线、3-Tab 核心导航）；单台 Ubuntu 24.04 LTS（`2 vCPU / 8 GB RAM + 2 GB swap`）隔离自托管；历史外部源一律只读（SQLite `mode=ro`） |
| 明确不做（Explicit Non-Goals） | **核心后端 LLM 与数据爬虫**：在 Core 进程内调用 LLM、从浏览器直接向 Core `/api/*` 发起写操作或引入 `useMutation`、内置任何新闻/X 爬虫或商业另类数据面板、允许回填历史 `NEWS_*` 指标；**Ring 2 禁区与无约束挖掘**：允许 Sidecar 接触 `TB_HUMAN_TOKEN` / OOS 揭封 / 自动晋级、允许 AI 执行本机 shell/git 或改写源码、离线无门禁 ML Alpha 工厂、影子纸盘浸泡账本、自由表达式 AST/GP 无约束挖掘；**券商执行与美元级个人账户域**：自动下单与订单确认、在 Core/公仓/邮件摘要内存储或输出任何美元净值/现金/股数/成本价/券商账号或个人持仓/仓位门槛明细、向公仓提交私有策略/事件或个人观察池种子；**UI 与其他**：浅色主题切换、独立 `/valuation` 顶级 Tab、私有闭源推送厂商锁定、复刻 TradingView 手画线与盘中分时图、主观买点价（`buy_zone`）/资金流估值乘数（`flow_regime_adj`）、加密货币/盘口撮合/日内高频/期权定价回测、每日全量重写估值档案（仅允许事件驱动 Delta 增量重估至 `pending_review`）、多用户 SaaS |
| 延后至 Future（Deferred） | **Phase 2 ML 模型接入**（严格通过 `target_exposure/1` 只读信号契约接入验证与组合层，训练/推理与核心引擎物理隔离）、HRP（层次风险平价）组合加权、`selection.leg_trend_windows` |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard` 与隐私卫生扫描）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构独立盲审与分层放行（`T1` 与 `gate_infra` 强制人工哈希签字 `land <branch> <patch-id8>`）。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`、Sidecar 私有 `holdings_weights.json`、`smtp.env` 与 `*.env`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
