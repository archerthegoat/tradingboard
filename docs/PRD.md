# tradingboard PRD（v6.0 · AI-Native `/max`）

## 定位

**100% 开源纯净、AI-Native 的 Refined High-Legibility Obsidian Dark 机构级量化与宏观纯只读可视化终端（`0 useMutation`，永久暗色单主题、无浅色切换）+ 确定性 CLI / HTTP API 控制面**：明确定位为**个人中低频风控雷达、客观事实底座与低自由度基准/防御规则及宏观事件数学证伪引擎**——**绝非黑盒机构 ML Alpha 工厂或自动下单平台**。由外部 Agent 或终端经由结构化 `tb` CLI 与 HTTP JSON API 驱动数据运维、估值档案、两阶段策略/事件证伪与蒙特卡洛压力测试；Web 看板收口为零写操作、高可读性的极简暗色只读终端（打开浏览器或运行 `tb` CLI 即可独立使用，不依赖外部私有工作区）。

**核心边界原则：代码管事实、数值引擎与量化硬门禁，外部 Agent / LLM 管研究与判断；开源纯引擎、单一自托管运行库与外部私有研究/执行闭环彻底物理分离。**
- **本开源仓库（公仓纯软件引擎）**：
  - **AI-Native 确定性控制面（`tb` CLI + HTTP JSON API）**：统一结构化 JSON 信封（含 `tb.error/1` 错误契约与 10 语义退出码）及 `--db` / `--api` 双通道，覆盖数据同步/新鲜度/隔离自愈（`tb data unquarantine --heal`）、观察池管理、市场/宏观/广度/波动/36-ETF 跨资产/板块/估值/无头选股查询、数值量化诊断（`tb math`）、单命令两阶段策略/事件 Dev 资格核验（`tb strategies qualify` / `tb events qualify`）、不可篡改账本校验（`tb ledger verify`）、蒙特卡洛模拟（`tb simulate`）及只读 `target_exposure/1` 信号读回；实施双密钥物理隔离（`TB_AGENT_TOKEN` 仅限只读与 Dev 试算；`TB_HUMAN_TOKEN` 独占 OOS 揭封、`publish` 与 `promote`，且 `TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed）。
  - **100% 纯只读 Refined High-Legibility Obsidian Dark 终端（`0 useMutation`，4 大工作台 + 全局 `⌘K` 速览）**：坚持暗色单主题（无浅色切换）、**全站 `≥12px` 排版底线**、**4 级明度层级**（底布 / 容器 / 悬浮选中 / 高对比数据）、**统一单引擎暗色图表**（`lightweight-charts` v5 为主 + 极简 RRG SVG）与 **`≥55%` 视觉噪音减法**，聚焦 **`市场`（`/market`）/ `估值事实`（`/valuation`）/ `实战雷达`（`/radar`）/ `量化验证`（`/quant`）**（热键 `1–4`，保留全部旧路由重定向）。
  - **中低频风控与低自由度规则数学证伪引擎（日频/周频/月频）**：聚焦五大支柱——① **严防未来函数**（点时截断 + 因果滞后 + `10×` 未来篡改负向单测）；② **跨品种与多波动周期稳定性**（因果四态波动分层 + 36-ETF 零重调参泛化矩阵）；③ **波动率与相关性一等公民**（因果 EWMA / GARCH(1,1)、波动率目标、Volatility Drag、Historical ES/CVaR、Ledoit-Wolf 收缩协方差与 PCA $N_{\text{eff}}$）；④ **低换手实盘摩擦与基准模板**（Stage A/B 同权重算术摩擦、Reality Gap、`strategy/2` 调仓周期/漂移容忍带、`strategy/3` `defensive_asset` / `exit_rank_buffer` / 因果宏观直连与 `examples/strategies/` 5+1 套经典公开基准模板）；⑤ **独立蒙特卡洛最坏情景回撤门禁**（Dev `MinTRL` + `regime_stability` + 3 组持久化 Dev MC 下 P95 MaxDD `<= max_tolerable_dd_pct` 硬接入 OOS 揭封前置门控）。
  - **开源纯净红线**：仓库内永不存放个人持仓、券商/IBKR 凭据、真实个股档案种子或私有挖掘事件/策略；**后端永不无人值守调用 LLM、绝不内置 LLM 聊天、永远不自动下单**（券商同步、个人账户/持仓/仓位纪律与下单确认严格留在物理隔离的外部私有交易助手）。
- **单一自托管运行库（gitignored `data/tradingboard.sqlite`，默认仅回环监听 `127.0.0.1:4200`）**：承载公开行情/分红事实/宏观/36-ETF/长历史估值/SEC 财报快照（含 `40-F`），以及受控 CLI/API 写入的私有事件、策略、不可篡改 `event_trials` / `strategy_trials` 试验账本、`simulation_runs` 模拟快照与已发布估值研究档案（`dossier/1`）。
- **三条物理与权限隔离的 7×24 自动化闭环边界**（严禁混用凭据与宿主机权限）：
  1. **Loop (a) 7×24 公仓软件工程 Mode B PR 工厂**：仓内版本化可复现模板（`scripts/mode_b_worker.py`、`ops/systemd/tb-agent-pr-worker.{service.tmpl,timer}`、`.github/ISSUE_TEMPLATE/agent_task.yml` 与周度只读技术债候选 Issue 扫描器）；运行于无 `sudo`、内核防火墙阻断 `:4200` 的隔离远程节点，仅持专用非 Owner GitHub App（关 `workflows`/`administration`）配合 `agent/**` Ruleset；`check_bot_pr_guard.py` 拆分生产 vs 测试/夹具独立 LOC 口径，**完整保留** `T1` / `domain/**` / `gate_infra` / `docs/PRD.md` / 零 Bypass / 反自评 / Owner `agent-ok` 溯源硬锁。
  2. **Loop (b) 7×24 外部私有因子/策略研究与两阶段数学证伪闭环（严格私有）**：运行于物理隔离的外部私有研究工作区（**零公仓 GitHub 写权限**，仅持 `TB_AGENT_TOKEN` 经 `tb` CLI / 内网 HTTP API 访问，私有假设与结果绝不入公仓）。采用**两阶段防 FDR 爆炸流水线**：**Stage 1** 走零账本无状态 `backtest` 极速预筛，拦截劣质假设、绝不消耗或污染 FDR 试错数 $M$；**Stage 2** 仅对预筛幸存者按配额调用单命令幂等 `tb strategies qualify` / `tb events qualify`（Dev `explore` + `tb math` + 3 组 Dev MC `--save`）并由外部零上下文 Role-3 生成反方证伪批判，汇总入 **Daily Human OOS Review Inbox**；OOS 揭封（`promote-check`）、挂出（`publish`）与晋级（`promote`）**必须由人工持 `TB_HUMAN_TOKEN` 显式放行**。
  3. **Loop (c) 外部事件驱动估值研究档案 Worker**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），**事件驱动**（新标的 / 触发器命中 / 7 日内财报 / 价格穿越目标 / 超期复核，绝非每日全量重写），强制经 `tb valuation dossier validate` 与零 LLM `verify-grounding` 数值/PIT 校验后写入运行库。
- 观察池标的仅通过 CLI/API、运行库或 `.gitignore` 隔离的 `.local/` 读取，严禁硬编码个人持仓进仓库。

## 核心原则

1. **纯事实输出，零操作指令。** 所有价格、广度、IV 分位、相对强弱、估值事实、回测与蒙特卡洛统计均由本仓确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值；仅策略现金端 `US3M` Act/365 计息允许按最新可用定盘日跨美债单休假期计提 `≤5` 自然日，超限仍 fail-closed）；看板不输出指令型操作文案，`target_exposure/1` 仅输出面向公共基准的归一化模型暴露 `[0, 1]`（缺失严格 `null`，绝不为 `0`）与原始价客观参考位；所有历史统计必须标明**独立轮次**与**相对基准的超额**。
2. **双轨确定性数值引擎：冻结历史账本连续 + `strategy-proto-v1.3` 50× NumPy 加速。** 后端使用 PyPI 预编译 **`numpy` + `scipy`**（`uv.lock` 锁版本，systemd 与 CI 统一单线程 BLAS `OPENBLAS_NUM_THREADS=1`/`OMP_NUM_THREADS=1`/`MKL_NUM_THREADS=1`）。既有 `strategy-proto-v1.0`/`v1.1`/`v1.2` 及 `event_trials` 耦合纯 stdlib 模块维持冻结以保障历史 SHA-256 账本哈希逐字节连续；v6.0 新增独立协议版本 **`strategy-proto-v1.3`**，在版本门控下启用 NumPy 向量化原语、不可变 `MarketDataBundle` 跨高原/WF 复用与批量 BLAS/NumPy 匹配零模型（较纯 Python 提速 `~50×`），并同步向量化非账本横截面循环与蒙特卡洛。全部 `domain/` 模块永久强制：**严格零 I/O、零 `adjclose`、零未来函数（点时截断 + `10×` 未来篡改负向单测）、`BARE_IF_LIMIT = 0`、失败闭环（缺失输出 `None` + `missing_reason`，绝不泄出 `NaN`/`Inf`）、AST 禁全局 RNG（仅限 SHA-256 派生种子局部生成器）**。
3. **高性能单库数据底座、数据诚实与防幻觉门禁。** SQLite 读路径采用线程局部只读连接池 + `1 GiB` `mmap` + WAL `synchronous=NORMAL` + `WITHOUT ROWID` 紧致存储（`financial_facts` 归一化 `concept_id` + `daily_bars`，单库瘦身 `~45%`）与右边缘索引查询；强制 SP500 广度 **≥95% 成分覆盖率门禁**（含 252 日完整历史）、板块基本面 **≥70% 覆盖率门禁**、显式幸存者偏差标注、36-ETF 全覆盖 + `tb data unquarantine --heal` + SEC EDGAR `40-F`、Shiller CAPE 月度发布滞后截断、SPX GEX 诚实预留槽、长桥 ETF 资金流标注为**盘中大单/主动流向代理**，以及 `dossier/1` 零 LLM `verify-grounding`（容差 + `tb_data_hash` + PIT 时间线，编造数值或覆盖 `null` 直接 `422` 拒收）。
4. **Refined High-Legibility Obsidian Dark 视觉与架构减法不变量。** 永久锁定暗色单主题（无浅色切换）与 **100% 纯只读（`0 useMutation`，`readonlyGuard.test.ts` 门禁）**：① 全站字体 `≥12px`、主数据 `tabular-nums`；② 4 级明度层级与克制语义色；③ 统一 `lightweight-charts` v5 单图表引擎（解除 `minBarSpacing` 长区间裁切、同步 `TimeRange` 对齐，保留极简 RRG SVG）；④ `≥55%` UI 视觉与胶水代码减法（移除开发者内部术语、消除启动 7 路由预取风暴、按页签惰性加载、收口单页读接口与统一 `openapi-fetch` 查询层、`useGenerationSync` 谓词失效）。
5. **AI-Native 双密钥物理隔离与开源纯净。** `tb` CLI 保持 `stable` / `experimental` 分级契约、向后兼容既有只读命令与 `--db`/`--api` 双通道；`TB_OOS_PEEK_POLICY` 默认 fail-closed **`human_only`**、`resolve_request_actor()` 缺失默认 **`"agent"`**；`TB_AGENT_TOKEN` 永久 `403`/exit `14` 拦截 `promote-check` / `publish` / `promote`，`TB_HUMAN_TOKEN` 独占 OOS 揭封与晋级（含本地 `--db` 模式强制校验）；`dossier/1` 与观察池 schema 硬拒个人持仓、股数、成本、仓位比例或买卖指令。
6. **零 Bypass Ruleset、并行门控与异构盲审。** 公仓 `main` 维持严格零 Bypass Ruleset（PR + 4 项 CI + `--no-ff`），本地 `Makefile` 与 CI 统一 `pytest-xdist --dist worksteal` 并行测试 + 串行 `perf_gate`，叠加 `make check`、`verify-tradingboard` 与异构独立盲审（详见 [GOVERNANCE.md](GOVERNANCE.md)）。

## v6.0 4 大纯只读工作台与 Agent 控制面全景

| 工作台 / 平面 | 路由（兼容旧路由） | 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- | --- |
| **工作台 1：市场（Market · 只读）** | `/market`（热键 `1`；兼容 `/overview`、`/breadth`、`/volatility`、`/sectors`、`/screener`、`/momentum`） | 4 二级 Tab 宏观与风险指挥台（按页签惰性拉取）：① `概览 & 双平面雷达`（2 平面 4 支柱宏观雷达 + 告警条 + 共现矩阵）；② `宏观与流动性`（多年度联动图 + 资金管道）；③ `36 ETF 跨资产 & 波动`（36-ETF 记分板 + CBOE 6 期限 IV + 因果 EWMA/GARCH + PCA $N_{\text{eff}}$ & Ledoit-Wolf 相关矩阵）；④ `广度 & 板块轮动`（252 日完整广度 + `TimeRange` 同步图 + 17 核心赛道 RRG/周期一致） | `GET /api/screens/{market,macro-charts,macro-charts/vol/{sym},breadth,volatility,sectors,sector}`、`GET /api/events/{id}/co-occurrence`、`POST/GET /api/math/*`、`tb snapshot *`、`tb math *` |
| **工作台 2：估值事实（Valuation · 只读）** | `/valuation`（热键 `2`） | 零人工客观估值事实收件箱：默认常驻客观事实栈（成熟盈利/缺失数据精确区分、5 年自身历史估值带、财务体检卡、5 年倍数图、正向 FCF 门控 Reverse DCF、SEC `10-K/10-Q/20-F/40-F`），并列只读展示 `verify-grounding` 核验后的 `dossier/1`；全局 `⌘K` `QuickFactDrawer` 缓存加速且诚实区分加载/报错/无 SEC 状态 | `GET /api/screens/{valuation,quick-fact/{sym},search-index}`、`GET /api/valuation/{history/{sym},dossiers/*}`、`tb valuation {facts,history,calc,dossier}`、`tb watchlist *` |
| **工作台 3：实战雷达（Radar · 只读）** | `/radar`（热键 `3`；兼容 `/events` 与 `/events?view=radar`） | 60 秒晨间实战驾驶舱（收口至单读接口 BFF，零开发者术语）：生效已发布宏观/行业事件 + 历史共现 + 因果 `[t-4, t]` 正交多支柱共振 + 已晋升策略实时只读 `target_exposure/1` 暴露与 ATR 参考位 + 零 OOS 泄露冻结观察池 | `GET /api/screens/radar`、`GET /api/events/{radar,{id}/co-occurrence}`、`GET /api/strategies/{id}/signal`、`tb events radar`、`tb strategy signal` |
| **工作台 4：量化验证（Quant Lab · 只读）** | `/quant`（热键 `4`；兼容 `/events?view=strategies\|lab\|review\|inbox`） | 量化证伪与模拟审计台（3 子页签按需加载）：`事件验证`（1990–2026 完整区间无裁切标点图、Dev/OOS、共现、波动热图）\| `策略验证`（跨协议一致 Leaderboard + Comparator + 同步 3 窗格 Tearsheet + Benchmark B + Reality Gap + MC 扇形/尾部直方图 + 危机解剖）\| `不可篡改账本`（`event_trials` + `strategy_trials` 4 触发器哈希链，持久化账本支持 `v1.0`/`v1.1`/`v1.2` 协议与两级 FDR；`v1.3` 为 Dev 向量化快路径） | `/api/events*`、`/api/strategies/{,trials,backtest,compare,{id}/tearsheet}`、`/api/simulations*`、`tb events *`、`tb strategies *`、`tb simulate *`、`tb ledger verify` |
| **无头引擎、7×24 闭环与 Agent 控制面** | 无独立 Web 页面 | ① 无头机构选股（~530 股，动量 v4 + Screener v5）；② 零付费 FMP 公开管道 + 36-ETF + `unquarantine --heal`；③ 双密钥双通道控制面 + 两阶段 `tb {strategies,events} qualify` + `strategy-proto-v1.3` 50× NumPy 引擎 + `examples/strategies/` 实测基准；④ 仓内可复现 Mode B Worker (`scripts/mode_b_worker.py` + `systemd` + 技术债扫描器) 与 `tradingboard-operator` Skill | `GET /api/screens/momentum`、`tb momentum scan`、`tb {strategies,events} qualify`、`tb data *`、`tb valuation dossier verify-grounding`、`tb schema {list\|<cmd>}` |

## v6.0 `/max` 四波次演进路线（与 [GOVERNANCE.md](GOVERNANCE.md) §3.10 对齐）

- **已完成历史基线（`v2.7`–`v5.0`，PR #58–#93）**：完成 v3.0–v3.3 公共数据/核心赛道 v2/事件与声明式策略验证引擎、v4.0 AI-Native 控制面/只读 4 工作台/量化数学与蒙特卡洛引擎、v5.0 Wave A–C（性能缓存、36-ETF、Obsidian Dark 初版、双平面宏观雷达、`⌘K`）及 Wave D（`D0`–`D4` 双密钥隔离、MC P95 回撤红线、`strategy/3` 与 5+1 模板、`verify-grounding`；`D5a` PR #93 CLI `--api` 全对等；`D5b` PR #92 巨石拆分）。
- **Wave 0（`v6-w0` · PRD v6.0、治理与文档减法）**：升级 `PRD.md` 至 v6.0、补齐 `GOVERNANCE.md` §3.10 与 `architecture.md`、清理退役 v1/v2 过时文档与旧设计预览稿（文本文档减重 `>40%`）。
- **Wave 1（`v6-w1` · 8 项线上缺陷根治 + SQLite / 查询 / 缓存 10×–550× 提速）**：
  - **后端（`v6-w1b`）**：修复广度 252 日历史截断（B1）、策略列表跨协议 `latest_trial` 分裂（B3，晋级门控仍严格锁定当前协议）、`quick-fact` 串行 7× 全估值慢查询（B5）、成熟股缺失 EPS 误判 `new`（B6）与板块条一致性（B7）；落盘线程局部 SQLite 只读连接池 + `1 GiB` `mmap` + `synchronous=NORMAL`、Migration #25 `financial_facts` `WITHOUT ROWID` + `concept_id` 归一化、紧致 `schema.sql` 加速测试库 `7×`、551× `bars_as_of_map`、批查去 N+1 / 双读消除、`memo` 全覆盖、`48×` NumPy `stretch_scorecard` 与 `Makefile` 并行单测对齐。
  - **前端（`v6-w1f`）**：修复广度 `TimeRange` 同步与标题（B1）、`minBarSpacing=0.05` 解除 1990–2026 截断（B2）、Leaderboard 跨协议裁决显示与账本徽章（B3）、移除启动 7 路由预取风暴并按页签启用查询（B4）、`QuickFactDrawer` 诚实加载/报错态（B5）、RRG 周期一致与 `SectorStrip` 语义对齐（B7）、清理裸技术词与顶栏零重叠（B8），以及 `useGenerationSync` 谓词失效与参数化查询 `gcTime` 上限。
- **Wave 2（`v6-w2` · Refined High-Legibility Obsidian Dark `/max` 前端重塑）**：全面落盘 `≥12px` 排版底线、4 级明度层级、统一单引擎暗色图表与 `≥55%` 视觉噪音减法；API 查询层收口（全量走 `openapi-fetch`、删除手写重复类型与同步 `localStorage` 阻塞）、新增 `/api/screens/radar` BFF 与 `/api/screens/search-index`、精简依赖与分包并提速 Vitest，永久保持 `0 useMutation`。
- **Wave 3（`v6-w3` · `strategy-proto-v1.3` 50× NumPy 引擎 + 后端深度减法）**：上线独立协议 `strategy-proto-v1.3`（NumPy 原语、不可变 `MarketDataBundle` 复用、批量 BLAS/NumPy 匹配零模型与 MC/协方差向量化，冻结并逐字节保持 `v1.0`/`v1.1`/`v1.2` 账本哈希连续）；后端结构减法（Pydantic 自动派生 CLI JSON Schema、收敛纯转发 Facade 与 `quant_math_api.py` 重复胶水、清理退役死代码/空表与统一刷新管道）。
- **Wave 4（`v6-w4` · 7×24 两阶段验证闭环 + 可复现 Mode B PR 工厂）**：
  - **Loop (b)**：交付单命令幂等 `tb strategies qualify` / `tb events qualify`（Stage 1 零账本 `backtest` 预筛 → Stage 2 配额封顶 Dev `explore` + `math` + 3× MC + 外部 Role-3 反方证伪契约 → Daily Human OOS Review Inbox，严格 `TB_AGENT_TOKEN` 零 OOS 接触），并补齐 6 套 `examples/strategies/` 真实行情 Dev 实测记录与运行手册。
  - **Loop (a)**：仓内版本化 `scripts/mode_b_worker.py`、`ops/systemd/tb-agent-pr-worker.{service.tmpl,timer}`、`.github/ISSUE_TEMPLATE/agent_task.yml` 与周度只读技术债候选 Issue 扫描器；校准 `scripts/check_bot_pr_guard.py` 拆分生产 vs 测试/夹具独立 LOC 口径（不放松任何安全、T1、domain、PRD 或反自评锁）。

## 全局决定、明确不做与延后边界

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 美股核心底池（SP500 + 科技篮子 ~530 只）+ 36 只美股上市跨资产公开可交易 ETF 池（策略可晋升宇宙限定公开可交易 ETF `N ≤ 50`）+ 公开宏观/估值/分红/期权 IV/期货/外汇序列 |
| 视觉与数据节奏 | **Refined High-Legibility Obsidian Dark** 暗色单主题纯只读终端（`0 useMutation`，无浅色切换，`≥12px` 排版底线）；中低频（日频/周频/月频）；轻量 Linux 云主机自托管（仅回环监听 `127.0.0.1:4200`）；历史外部源一律只读（SQLite `mode=ro`） |
| 明确不做（Explicit Non-Goals） | **黑盒机构 Alpha 工厂与无约束挖掘**：离线 LightGBM / Qlib ML Alpha 因子工厂、影子纸盘浸泡账本（`strategy_live_snapshots`）、重型 12 维 LLM 评测平台、商业另类数据面板与新闻爬虫、自由表达式 AST 或遗传编程（GP）无约束自动挖掘；**后端 AI 与无人值守实盘**：后端内置 LLM 聊天、后台调用 LLM、自动绕过 `TB_HUMAN_TOKEN` OOS 门禁晋级事件/策略；**券商执行与个人账户域（严格留在外部私有交易助手）**：自动下单与订单确认、个人持仓/券商/IBKR 同步、个人仓位纪律/现金下限/双穿透风控、在公仓提交私有策略/事件或个人观察池种子；**UI 与其他**：浅色主题切换、Web 看板人工写操作表单/按钮、主观买点价（`buy_zone`）/资金流估值乘数（`flow_regime_adj`）、加密货币/盘口撮合/日内高频/期权定价回测、每日全量重写估值档案、手画线、多用户 SaaS |
| 延后至 Future（Deferred） | 多策略组合合成器（`POST /api/strategies/combine`）、ERC / HRP 风险平价权重分配、`selection.leg_trend_windows`（待 v6.0 7×24 两阶段验证闭环与极简基准策略稳定运行后再评估） |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard`）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构独立盲审与分层放行（T1 强制人工哈希签字 `land <branch> <patch-id8>`）。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
