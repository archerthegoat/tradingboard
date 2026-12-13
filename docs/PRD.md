# tradingboard PRD（v4.0 · AI-Native）

## 定位

**100% 开源纯净、AI-Native 的美股与跨资产中低频研究引擎 + 纯只读可视化驾驶舱（`0 useMutation`）**：由 Agent 经由结构化 `tb` CLI 与 HTTP JSON API 驱动全部数据运维、估值档案、量化事件/策略验证与蒙特卡洛模拟生命周期；Web 看板收口为零写操作的高信噪比只读可视化终端（打开浏览器或运行 `tb` CLI 即可独立使用，不依赖任何外部私有工作区）。

**核心边界原则：代码管事实、数值引擎与量化硬门禁，外部 Agent / LLM 管研究与判断；开源纯引擎、单一自托管运行库与外部私有研究/执行闭环彻底物理分离。**
- **本开源仓库（公仓纯软件引擎）**：
  - **AI-Native Agent 控制面（`tb` CLI + HTTP JSON API）**：统一结构化 JSON 信封、语义化退出码与 `--db` / `--api` 双通道，覆盖数据同步/新鲜度、观察池管理、市场/广度/波动/板块/估值/无头选股事实查询、数值量化诊断（`tb math`）、事件与策略全生命周期验证、不可篡改账本校验（`tb ledger verify`）、蒙特卡洛模拟（`tb simulate`）及只读 `target_exposure/1` 信号读回；写接口统一由 `TB_WRITE_TOKEN`（开启时）保护，并强制执行不可绕过的代码级量化硬门禁。
  - **100% 纯只读 Web 看板（`0 useMutation`，4 大清晰只读工作台）**：保留清爽浅色专业终端风格，聚焦 **`市场`（`/market`）/ `估值事实`（`/valuation`）/ `实战雷达`（`/radar`）/ `量化验证`（`/quant`）**（热键 `1–4`，保留全部旧路由自动跳转兼容），彻底剥离人工新建/编辑/刷新/晋升表单与按钮，聚焦实时状态、客观估值事实、跨资产 PCA/波动率分层热图与蒙特卡洛扇形/尾部风险可视化。
  - **中低频量化引擎（日频/周频/月频，绝不做高频微结构）**：聚焦五大支柱——① **严防未来函数**（点时截断 + 因果滞后 + `10×` 未来篡改负向单测）；② **跨品种与多波动周期稳定性**（因果 Low/Normal/High/Crisis 四态分层 + 跨资产 ETF 零重调参泛化矩阵）；③ **波动率一等公民**（因果 EWMA / GARCH(1,1)、波动率目标、方差损耗 Volatility Drag、尾部 Historical ES/CVaR、Ledoit-Wolf 收缩协方差与 PCA 有效独立下注数）；④ **适度实盘摩擦**（Stage A/B 同权重算术摩擦与 Reality Gap）；⑤ **独立蒙特卡洛模拟阶段**（配对平稳/环形块自助法、因果时滞/摩擦/联合参数扰动、波动状态马尔可夫压力与 GARCH-FHS）。
  - **开源纯净红线**：仓库内永不存放个人持仓、券商/IBKR 凭据、真实个股档案种子或私有挖掘事件/策略，**后端永不无人值守调用 LLM，永远不自动下单**。
- **单一自托管运行库（gitignored `data/tradingboard.sqlite`，默认仅本机回环监听 `127.0.0.1:4200`）**：承载公开行情/分红事实/宏观/长历史估值/全底池 SEC 财报快照，以及用户或外部 Agent 经受控 CLI/API 写入的私有事件、策略、不可篡改 `event_trials` / `strategy_trials` 试验账本、蒙特卡洛模拟结果与已发布估值研究档案（`dossier/1`）。
- **三条物理与权限隔离的自动化闭环边界**（禁止混用凭据与宿主机权限）：
  1. **Loop (a) 公仓软件工程 PR 工厂（模式 B）**：运行于无 `sudo` 隔离账号与内核防火墙阻断 `:4200` / 元数据服务的远程开发工作区，仅持专用非 Owner GitHub App（关闭 `workflows`/`administration`），配合 GitHub 非 `agent/**` 分支推送锁定 Ruleset，仅推 `agent/issue-*` 分支与开 PR，严禁触碰 `domain/**` / `gate_infra` / `T1` / `docs/PRD.md`。
  2. **Loop (b) 外部量化事件/策略研究（方案 B · 严格私有）**：运行于外部私有研究工作区（**零公仓 GitHub 写权限，私有事件/策略绝不入公仓**），通过 `tb` CLI / 内网 HTTP API 跑完 `tb math` 诊断、不可篡改试验账本与 `tb simulate` 蒙特卡洛压力测试后，按显式确认策略与四重 `409` 硬锁推进晋升。
  3. **Loop (c) 外部估值研究档案 Worker**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），**事件驱动**（新指定标的 / 触发器命中 / 7 日内财报 / 价格穿越场景目标 / 超期复核，绝非每日全量重写），经 `tb valuation dossier validate` 校验后经受控 CLI/API 写入运行库。
- 观察池标的仅通过 CLI/API、运行库或 `.gitignore` 隔离的 `.local/` 读取，严禁硬编码个人持仓进仓库。

## 核心原则

1. **纯事实输出，零操作指令。** 任何价格、广度、IV 分位、相对强弱、估值事实、回测与蒙特卡洛统计均由本仓确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值；仅策略现金端 `US3M` 货币市场 Act/365 计息允许按最新可用定盘日跨美债单休假期计提 ≤5 自然日，超限仍 fail-closed，绝不适用于市场行情或信号输入）；看板不输出指令型操作文案，跨平面契约 `target_exposure/1` 仅输出面向公共基准的归一化模型暴露 `[0, 1]`（缺失时严格 `null`，绝不为 `0`）与原始交易价尺度客观参考位，不含股数、资金金额、账户占比或 `BUY/SELL` 指令；所有历史统计必须标明**独立轮次**与**相对基准的超额**（严禁用重叠交易日制造虚假样本量）。
2. **先立量化硬门禁，采用现代数值科学计算栈。** 正式废除因早期废弃 Cloudflare Workers 调研遗留的“零 `numpy`/`pandas`”限制：后端运行环境正式引入 PyPI 预编译 **`numpy` + `scipy`**（由 `uv.lock` 锁版本，生产 systemd 与 CI 固定单线程 BLAS `OPENBLAS_NUM_THREADS=1`/`OMP_NUM_THREADS=1`/`MKL_NUM_THREADS=1` 保障确定性与内存边界），并在后续表格、横截面或机器学习研究模块有充分依据时允许引入 **`pandas` 或可选研究框架（如 `qlib`）**；既有 v3.3 账本耦合纯 Python 模块（`verify_core.py`、`total_return.py`、`events_validation.py`、`strategy_spec.py`、`strategy_primitives.py`、`strategy_engine.py`、`strategy_validation.py`）冻结不变以保障既有 SHA-256 账本哈希逐字节连续。全部 `domain/` 模块（含 v4 新增 `quant_math.py`、`regime_stability.py`、`monte_carlo.py`）永久强制执行：**严格零 I/O、零 `adjclose`、零未来函数（必带点时截断与 `10×` 未来篡改负向单测）、`BARE_IF_LIMIT = 0`、失败闭环（缺失输出 `None` + `missing_reason`，绝不泄出 `NaN`/`Inf`），并由 AST 门控全面禁止全局随机状态（`np.random.seed`、`np.random.rand`/`randn`/`normal`、`random.seed`），强制使用 SHA-256 派生种子的局部生成器**。事件与策略验证继续共享 4 触发器不可篡改哈希链账本（`event_trials` / `strategy_trials`）、Purge/Embargo WF + 封存 OOS（≤3 次查看、182 日固定复检）、两级 Simes+BH+BB FDR（`q ≤ 0.10`）、分红两段式全收益 vs `US3M` 硬闸门、Benchmark B、Bartlett 核 Lo(2002) 夏普与诚实非矛盾 OOS 裁决。
3. **数据诚实与质量门禁。** SP500 内部广度强制 **≥95% 成分覆盖率门禁**、板块/行业基本面聚合序列（整体 PE、杠杆率、毛利率）强制 **≥70% 成分覆盖率门禁**（不足则输出 `null`，严禁补零或沿用过期财报），并均在界面与 CLI 中显式标明静态成分列表的幸存者偏差；标普长期估值序列（Shiller CAPE / ERP）严格按月度发布滞后点时截断；SPX GEX 仅预留扩展槽绝不硬凑；长桥指数 ETF 资金流强制标注为**盘中大单/主动流向代理**。
4. **纯只读 4 工作台与清爽浅色视觉纪律。** 保留清爽浅色专业金融终端风格，将 Web 端严格收口为 **100% 纯只读（`0 useMutation`）的 4 大核心工作台**（`市场` / `估值事实` / `实战雷达` / `量化验证`，热键 `1–4`；交互式选股页面下沉至外部消费端，本仓保留无头 `GET /api/screens/momentum` 与 `tb momentum scan` 引擎），估值台默认直接呈现零人工客观事实栈，单视图表格控制在 ≤7–8 列，不横向爆表。
5. **AI-Native 契约稳定分级与开源纯净。** `tb` CLI 按 `stable` / `experimental` 分级锁契约，向后兼容 v3.3 全部 18 条只读命令并扩展结构化错误信封（`tb.error/1`）、语义退出码与受控写/模拟/晋升控制面（OOS 窥探默认显式确认 `TB_OOS_PEEK_POLICY=confirm`，写接口支持 `TB_WRITE_TOKEN` 鉴权）；`dossier/1` 与观察池 API 在 schema 层硬拒绝任何个人持仓（含退役 `watchlist.holding=True`）、股数、成本、仓位比例或买卖指令。
6. **零 Bypass Ruleset 与异构盲审。** 公仓 `main` 启用严格零 Bypass GitHub Branch Ruleset（PR + 4 项 CI + `--no-ff`），叠加非 `agent/**` 分支锁定 Ruleset、`make check`、`verify-tradingboard` 与异构独立盲审（详见 [GOVERNANCE.md](GOVERNANCE.md)）。

## v4.0 4 大纯只读工作台与 Agent 控制面全景

| 工作台 / 平面 | 路由（兼容旧路由） | 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- | --- |
| **工作台 1：市场（Market · 只读）** | `/market`（热键 `1`；兼容 `/overview`、`/breadth`、`/volatility`、`/sectors`、`/screener`、`/momentum` 跳转） | 30 秒看清大盘风险、跨资产相关性与资金轮动：顶部 Regime + 告警条 + Funding Hero，下方 4 二级 Tab：`概览` \| `广度`（≥95% 门禁）\| `波动与跨资产`（CBOE 6 期限 IV + 资金管道 + 因果 EWMA/GARCH 波动率 + 跨资产 PCA 有效下注数与 Ledoit-Wolf 收缩相关矩阵）\| `板块与聪明钱`（17 核心赛道 + RRG + 伸展 + COT/大单代理） | `GET /api/screens/{market,breadth,volatility,sectors,sector}`、`POST/GET /api/math/*`、`tb snapshot *`、`tb math *` |
| **工作台 2：估值事实（Valuation · 只读）** | `/valuation`（热键 `2`） | 零人工客观估值事实收件箱：无需撰写档案即默认常驻完整客观事实栈（`ValuationContext` + 5 年自身历史估值价格带 + 客观财务体检卡 + 5 年倍数走势图 + 正向 FCF 门控 Reverse DCF），并列只读展示外部 Agent 发布的 `dossier/1` 版本演进与同业对标；彻底移除页面内增删观察池、补拉、手动改模型与情景表单 | `GET /api/screens/valuation`、`GET /api/valuation/dossiers/*`、`tb valuation {facts,history,calc,dossier}`、`tb watchlist *` |
| **工作台 3：实战雷达（Radar · 只读）** | `/radar`（热键 `3`；兼容 `/events` 与 `/events?view=radar`） | 纯只读日常监控驾驶舱：生效已发布宏观/行业事件 + 严格因果 `[t-4, t]` 正交多支柱共振 + **已晋升策略实时只读 `target_exposure/1` 暴露与 ATR 参考止损监控** + 零 OOS 泄露冻结观察池 | `GET /api/events/radar`、`GET /api/strategies/{id}/signal`、`tb events radar`、`tb strategy signal` |
| **工作台 4：量化验证（Quant Lab · 只读）** | `/quant`（热键 `4`；兼容 `/events?view=strategies\|lab\|review\|inbox`） | 纯只读验证与模拟审计台（3 平级子页签）：`事件验证`（历史标点、双阶段 Dev/OOS、波动周期热图）\| `策略与蒙特卡洛`（双基准记分卡、Reality Gap 瀑布、跨资产×波动周期稳定性热图、蒙特卡洛 P5–P95 净值扇形图与尾部 MaxDD/TUW/ES 分布、逐轮危机解剖）\| `不可篡改账本`（统一展示 `event_trials` + `strategy_trials` 4 触发器哈希链与两级 FDR） | `/api/events*`、`/api/strategies*`、`/api/simulations*`、`tb events *`、`tb strategies *`、`tb simulate *`、`tb ledger verify` |
| **无头引擎 & Agent 控制面** | 无独立 Web 页面 | ① 无头机构质量选股引擎（SP500 + 科技篮子 ~530 只，动量 v4 + Screener v5）；② 公开零付费 FMP 数据管道（Massive/Yahoo/FRED/CBOE/CFTC/SEC EDGAR/分红事实表 `dividends` + 跨资产 ETF 池）；③ 双通道（`--db`/`--api`）全生命周期 `tb` CLI 控制面与 `tradingboard-operator` Skill | `GET /api/screens/momentum`、`tb momentum scan`、`tb data *`、`tb math *`、`tb simulate *`、`tb schema {list\|<cmd>}` |

## v4.0 AI-Native 演进路线（Wave 1–5，与 [GOVERNANCE.md](GOVERNANCE.md) 注册表对齐）

- **已完成基线（`v2.7`～`v3.3` + `v4.0-p0`）**：完成 v3.0 公共数据/无头选股/事件底座、v3.1 核心赛道 v2、v3.2 事件三子页与估值客观价格带、v3.3 声明式策略验证引擎与 `target_exposure/1` 契约，以及 `v4.0-p0`（PR #58）首版客观估值体检与失败事件默认折叠。
- **Wave 1A（`v4-1a`，T1 PRD 与科学计算底座）**：升级 `PRD.md`、`GOVERNANCE.md`、`architecture.md` 至 v4.0；正式引入 PyPI `numpy>=2.2,<3` + `scipy>=1.15,<2` 与 `uv.lock`；在 systemd 与 CI 固定单线程 BLAS；新增 `test_v4_domain_purity.py` 锁定 v3.3 冻结纯 stdlib 边界及 v4 数值域零 I/O / 零 `adjclose` / 零全局 RNG 门控。
- **Wave 1B（`v4-1b`，T1 CLI 控制面底座与写鉴权统一）**：交付 `tb.error/1` 结构化错误与 10 语义退出码、向后兼容 Envelope 1.1、`--db`/`--api` 双通道、`tb data {status,stale}`、`tb ledger verify`、全写接口统一 `TB_WRITE_TOKEN` 鉴权、退役 `watchlist.holding=True` 写路径与清理死代码 `get_deepseek()`。
- **Wave 2（`v4-2`，T2 100% 纯只读 Web 看板与 4 工作台 IA）**：清除前端全部 15 个 `useMutation` 与表单抽屉并设立 `readonlyGuard.test.ts` 零写操作静态门禁；估值台常驻零人工事实栈；上线 4 顶栏只读工作台（`市场`/`估值事实`/`实战雷达`/`量化验证`）与完整旧路由重定向。
- **Wave 3A（`v4-3a`，T1 量化数学、因果波动率与跨资产稳定矩阵）**：新增 `domain/quant_math.py`（MinTRL、TUW、Acerbi-Tasche Historical VaR/ES、Newey-West HAC 因子 OLS、Volatility Drag、Ledoit-Wolf 收缩协方差、PCA 与 Meucci 有效独立下注数、ACF/Ljung-Box/ADF/OU Half-Life、因果 EWMA 与因果 GARCH(1,1)）与 `domain/regime_stability.py`（因果四态波动分层 + 7 类跨资产 ETF 稳定矩阵与美股上市跨资产 ETF 扩充）。
- **Wave 3B（`v4-3b`，T1 独立蒙特卡洛模拟阶段）**：新增 `domain/monte_carlo.py`（配对平稳/环形块自助法、因果时滞+摩擦冲击+联合参数扰动、因果波动状态马尔可夫块压力 + GARCH(1,1)-FHS/Student-t 压力；统一 `MonteCarloReport` 分位/尾部/破产概率与紧凑扇形图载荷；SHA-256 锁种 + 局部 `PCG64` + 反 OOS 泄露门控）。
- **Wave 4（`v4-4`，T1 全生命周期 Agent 控制面 + Math/Simulate API/CLI）**：补齐 `tb data`/`watchlist`/`events`/`strategies`/`math`/`simulate` 全量 CLI 与 API、受控 `--confirm-oos-peek`/`--confirm-publish`、持久化 `simulation_runs` 读回表、同步 OpenAPI 与重写 `tradingboard-operator` Skill。
- **Wave 5（`v4-5`，T1 只读看板 v4 量化可视化与 `verify-tradingboard` 同步）**：上线跨资产 PCA/收缩相关矩阵、波动周期热图与蒙特卡洛扇形/尾部风险面板，并同步 `verify-tradingboard` 完成孤立库全栈验收。

## 全局决定与明确不做

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 美股核心底池（SP500 + 科技细分篮子 ~530 只）+ 美股上市跨资产公开可交易 ETF 池（宽基、11 板块、行业、美债/信用、黄金/大宗、外汇与国际股票 ETF 如 `EFA/EEM/EWJ/VGK`，支撑跨品种与多波动周期稳定性验证；策略可晋升宇宙限定公开可交易 ETF `N ≤ 50`）+ 公开宏观/估值/分红/期权 IV/期货/外汇序列 |
| 数据节奏与部署 | 中低频（日频/周频/月频），开盘前基于上一完整交易日收盘数据运行；常开轻量 Linux 云主机自托管单用户运行（仅回环监听 `127.0.0.1:4200`）；外部历史源一律只读（SQLite `mode=ro`） |
| 明确不做 | 个人持仓管理、IBKR/券商同步、个人仓位纪律/现金下限/双穿透风控、主观买点价/择时交易信号（`buy_zone`）/主观资金流估值乘数（`flow_regime_adj`）、自由表达式 AST 或遗传编程（GP）无约束自动挖掘、绕过量化门禁的黑盒实盘选股、加密货币/盘口队列撮合/日内高频/期权定价回测、自动下单、后台无人值守调用 LLM 或无人值守实盘循环、自动绕过 OOS 门禁晋级事件/策略、Web 看板人工写操作表单/按钮、每日全量重写估值档案、在公仓提交私有事件/策略或个人观察池种子、直接依赖非 PyPI 教学 Git 仓库、暗色主题重做、新闻爬虫、手画线、多用户 SaaS |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard`）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构独立盲审与分层放行（T1 强制人工哈希签字 `land <branch> <patch-id8>`）。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
