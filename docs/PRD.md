# tradingboard PRD（v3.3）

## 定位

**100% 开源纯净、独立可用的美股多空研究终端 + 确定性市场事实、内部广度、期权 IV、无头（API/CLI）机构质量选股引擎、无状态估值研究、宏观/行业量化事件验证引擎与声明式量化策略验证引擎（事件组合 + 低频日频 CTA，输出无状态只读 `target_exposure/1` 契约）**（打开浏览器或运行只读 `tb` CLI 即可独立使用，不依赖任何外部私有工作区）。

**核心边界原则：代码管事实与确定性验证，LLM 管研究与判断；开源纯引擎、单一自托管运行库与外部私有研究/执行闭环彻底物理分离。**
- **本开源仓库（公仓纯软件引擎）**：负责零付费 FMP 公开行情/分红事实/宏观/标普估值/期权 IV/广度/SEC EDGAR 财报数据管道、**3 大核心交易工作台**（`市场` / `估值台` / `事件研究`〔v3.3 在 `/events` 下扩展 `策略验证` 子页签，保持 3 顶栏工作台与热键 `1–3`〕，保留清爽浅色专业终端视觉风格，旧路由 `/overview`、`/breadth`、`/volatility`、`/sectors` 自动定位至市场子页签，退役路由 `/screener` 与 `/momentum` 收口跳转至 `/market`）、带 `schema_version` / `stability` 分级与 `{code, label}` 机器枚举的只读 `tb` CLI（含离线 `tb schema <cmd>`、`tb strategy {backtest,signal}`）与 HTTP API（完整保留无头质量选股器引擎 `GET /api/screens/momentum` + `tb momentum scan` 及只读 `GET /api/strategies/{id}/signal` 供外部消费工作区接入）、无状态情景计算器、估值研究档案、宏观/行业事件验证引擎与声明式策略验证引擎；**仓库内永不存放个人持仓、券商/IBKR 凭据、真实个股档案种子或私有挖掘事件/策略**（未来仅可提供纯教学样例文件 `examples/`，默认不自动入库），**后端永不无人值守调用 LLM，永远不自动下单**。
- **单一自托管运行库（gitignored `data/tradingboard.sqlite`，默认仅本机回环监听）**：承载公开行情/分红事实/宏观/长历史估值/全底池 SEC 财报快照，以及用户或私有研究 Agent 经内网 HTTP API 写入的私有已晋级事件与策略、不可篡改 `event_trials` / `strategy_trials` 试验账本与已发布估值研究档案（`dossier/1`）。
- **三条物理与权限隔离的自动化闭环边界**（禁止混用凭据与宿主机权限）：
  1. **Loop (a) 公仓软件工程 PR 工厂（模式 B）**：运行于无 `sudo` 隔离账号与内核防火墙阻断 `:4200` / 元数据服务的远程开发工作区，仅持专用非 Owner GitHub App（关闭 `workflows`/`administration`），配合 GitHub 非 `agent/**` 分支推送锁定 Ruleset，仅推 `agent/issue-*` 分支与开 PR，严禁触碰 `domain/**` / `gate_infra` / `T1` / `docs/PRD.md`。
  2. **Loop (b) 外部量化事件挖掘（方案 B · 严格私有，借鉴 WorldQuant 正交因子 / Qlib 评估范式）**：运行于外部私有研究工作区（**零公仓 GitHub 写权限，私有事件绝不入公仓**），按人工设定的经济原理方向（宏观估值+恐慌+流动性、大周期左侧抄底、以及**板块/行业级估值与杠杆事件**如半导体整体 PE/杠杆率）生成声明式 `EventSpec` JSON，强制经由只增不改试验账本 `POST /api/events/trials` 接受专业量化回测协议 v2 验证，**仅人工审阅晋级后**才写入运行库挂到总览。
  3. **Loop (c) 外部估值研究档案 Worker**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），**事件驱动**（新指定标的 / 触发器命中 / 7 日内财报 / 价格穿越场景目标 / 超期复核，绝非每日全量重写），经 `tb valuation dossier validate` 校验后经内网 `PUT /api/valuation/dossiers/{sym}` 写入运行库。
- 观察池标的仅通过 CLI 参数、运行库或 `.gitignore` 隔离的 `.local/` 读取，严禁硬编码个人持仓进仓库。

## 核心原则

1. **纯事实输出，零操作指令。** 任何价格、广度、IV 分位、相对强弱、估值事实与回测统计均由本仓确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值；仅策略现金端 `US3M` 货币市场 Act/365 计息允许按最新可用定盘日跨美债单休假期计提 ≤5 自然日，超限仍 fail-closed，绝不适用于市场行情或信号输入）；看板不输出指令型操作文案（如总览不含「保持保守」），跨平面契约 `target_exposure/1` 仅输出面向公共基准的归一化模型暴露 `[0, 1]`（缺失时严格 `null`，绝不为 `0`）与原始交易价尺度客观参考位，不含股数、资金金额、账户占比或 `BUY/SELL` 指令；所有历史统计必须标明**独立轮次**与**相对基准的超额**（严禁用重叠交易日制造虚假样本量）。
2. **先立量化硬门禁，再开自动挖掘。** `domain/` 纯 Python 零 I/O、零 `pandas`/`numpy`、零 `adjclose`、零未来函数（必带点时截断与 10× 未来篡改负向单测）；事件验证与策略验证通过 `domain/verify_core.py` 共享不可绕过的预注册 4 触发器哈希链账本（`event_trials` / `strategy_trials`）、Purge/Embargo Walk-Forward + 封存 OOS（≤3 次查看、182 日固定复检）、全局两级 Simes+BH+BB FDR（`q ≤ 0.10`）、单危机剔除与参数高原检验；策略验证叠加单一引擎 Stage A/B 同权重算术摩擦、分红事实两段式全收益 vs `US3M` 硬闸门、分窗暴露匹配静态基准（Benchmark B）、环形时间平移 / 条件区间洗牌零假设、Bartlett 核 Lo(2002) 夏普修正与诚实非矛盾 OOS 裁决。
3. **数据诚实与质量门禁。** SP500 内部广度强制 **≥95% 成分覆盖率门禁**、板块/行业基本面聚合序列（整体 PE、杠杆率、毛利率）强制 **≥70% 成分覆盖率门禁**（不足则输出 `null`，严禁补零或沿用过期财报），并均在界面与 CLI 中显式标明静态成分列表的幸存者偏差；标普长期估值序列（Shiller CAPE / ERP）严格按月度发布滞后点时截断；SPX GEX 仅预留扩展槽绝不硬凑；长桥指数 ETF 资金流强制标注为**盘中大单/主动流向代理**。
4. **3 工作台清晰层级与清爽浅色视觉纪律。** 保留当前清爽浅色专业金融终端风格，将 Web 端聚焦为 **3 个高信噪比核心工作台**（`市场` / `估值台` / `事件研究`，热键 `1–3`；交互式选股页面与个人预设下沉至外部交易助手消费端，本仓保留无头 `GET /api/screens/momentum` 与 `tb momentum scan` 引擎），每屏明确「主结论 Hero → 可切换视图 → 侧边速览抽屉」三级层级，单视图表格控制在 ≤7–8 列，不横向爆表。
5. **契约稳定分级与开源纯净。** `tb` CLI 按 `stable` / `experimental` 分级锁契约；`dossier/1` 在 schema 层（`extra="forbid"` + 仓位/交易指令词黑名单）硬拒绝任何个人持仓、股数、成本、仓位比例或买卖指令，`tb` CLI 保持严格只读。
6. **零 Bypass Ruleset 与异构盲审。** 公仓 `main` 启用严格零 Bypass GitHub Branch Ruleset（PR + 4 项 CI + `--no-ff`），叠加非 `agent/**` 分支锁定 Ruleset、`make check`、`verify-tradingboard` 与异构独立盲审（详见 [GOVERNANCE.md](GOVERNANCE.md)）。

## v3.0 3 大核心工作台与无头引擎全景

| 工作台 / 引擎 | 路由（兼容旧路由） | 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- | --- |
| **工作台 1：市场（Market）** | `/market`（兼容 `/overview`、`/breadth`、`/volatility`、`/sectors` 自动定位至对应子页签；退役 `/screener` 与 `/momentum` 跳转 `/market`） | 30 秒看清大盘风险与资金轮动：顶部高对比 **Regime + 已挂出事件告警条 + Funding 管道 Hero**，下方 4 个二级 Tab：`概览与轮动`（主趋势 + 11 板块与 17 核心赛道 RRG 精华）\| `广度结构`（≥95% 门禁 + 大小盘背离）\| `波动与流动性`（CBOE 6 期限 IV + 资金管道 + 信用表）\| `板块与聪明钱`（完整 RRG + 伸展分位 + COT/大单代理） | `GET /api/screens/{market,breadth,volatility,sectors}`、`tb snapshot {market,breadth,volatility,sectors,holdings}` |
| **工作台 2：估值台（Valuation）** | `/valuation`（热键 `2`） | 按「需关注优先级」排序的观察池研究收件箱（触发器命中 / 7 日财报 / 新 10-Q·10-K 申报 `filing_since_research` / 破目标价或漂移 ≥25% / 超期复核），观察池表（≤7 列）集成**客观「5 年自身历史估值价格带（P20/P50/P80）」分位位置**（按商业模式分发，强周期抑制高峰低 PE 陷阱，非择时买点信号）；单票主视图集成**客观宏观/板块背景条 `ValuationContext`**（`REAL10Y`、板块 RRG 象限/RS、风险灯号，尊重 `?as_of=`，零主观顺逆风标签或资金乘数）、Bear/Base/Bull 目标价轨道、3 条核心论点、**基于 `dossier/1` 历史版本派生的 `v1 → v2 → v3` 增量演进时间轴**（不升级 `dossier/2`、不内置新闻爬虫，业务/新闻增量由外部私有 Loop c Worker 触发）及正向 FCF 门控 Reverse DCF 敏感性区间；原始财务、同业矩阵与无状态情景计算（支持历史带预填 What-If）收于右侧抽屉 | `GET /api/screens/valuation`、`POST /api/valuation/calc`、`/api/valuation/dossiers/*`、`tb valuation {facts,calc,dossier}` |
| **工作台 3：事件研究（Events Hub）** | `/events`（热键 `3`，含 `策略验证` 子页签 `?view=strategies`） | **生效事件雷达 + 晋升审核 + 事件实验室 + v3.3 声明式策略验证**（方案 B 严格私有）：① 生效事件雷达 + 目标标的（`SPX`/板块 ETF）历史触发标点图与 5 档收益明细；② Agent 挖掘与晋升审核收件箱（Protocol v2.1 两级 FDR / 封存 OOS 四重 409 硬锁）；③ 手写事件实验室；④ **v3.3 策略验证子页签**（封闭 9 原语 + 锁定 `event_spec_hash` 组合、单引擎 Stage A/B 与 Reality Gap 瀑布图、分窗 Benchmark B、逐轮危机解剖表与只读 `target_exposure/1` 契约，详见 [strategies.md](modules/strategies.md)） | `/api/events*`、`/api/strategies*`、`tb event-backtest --spec`、`tb strategy {backtest,signal}`（`experimental`） |
| **无头引擎：机构质量选股器（Headless Screener）** | 无独立 Web 页面（`/screener`、`/momentum` 跳转 `/market`） | **面向外部消费工作区的无头只读量化选股引擎**（底池：SP500 + 科技细分篮子 ~530 只）：提供 v4 风险调整动量评分、v5 机构级流动性/波动/缺口过滤、点时 SEC EDGAR 盈利/成长/估值过滤（`min_market_cap`、`require_positive_net_income`、`require_positive_ocf`、`min_revenue_yoy_pct`、`min_gross_margin_pct`、`max_ttm_pe`）与周度变动（`weekly_delta`），供下游交易助手承接个性化预设与组合筛查 | `GET /api/screens/momentum`、`tb momentum scan`（`experimental`） |
| **底层：宏观/估值/分红/行业因子与 CLI 契约** | — | 零付费 FMP 公开管道：Massive/Yahoo/FRED（含 `HY_OAS` 1996+ 全历史回补）/CBOE/CFTC/长桥 + **不可变分红事实表 `dividends`（Yahoo `events=div`，零改动 `daily_bars` 拆股原始价基准，支撑纯域两段式全收益核算）** + **免费标普长期估值（Shiller `SPX_CAPE` / `SPX_ERP` 点时月滞后）** + **全底池 SEC EDGAR 免费财报 & 板块/行业点时聚合基本面序列**（`SECTOR_PE:<SYM>`、`SECTOR_DEBT_EQUITY:<SYM>`、`SECTOR_NET_DEBT_EBITDA:<SYM>`、`SECTOR_GROSS_MARGIN:<SYM>`，支持 `EventSpec.target_symbol` 评估指定板块/行业收益） | `make refresh`、`make refresh-fundamentals`、`scripts.refresh --weekly`、`tb schema {list\|<cmd>}`、`tb legacy check`、`tb warm` |

## v3.0 分阶段路线（与 [GOVERNANCE.md](GOVERNANCE.md) 注册表对齐）

- **已完成基线（`v2.7` 全量）**：完成干净公仓 `v2.7.0` + 零 Bypass `main` Ruleset、Phase 1 UI 瘦身 3 刀、Phase 2 Events Protocol v2 + 不可变 `event_trials` 账本、`verify-tradingboard` v2.7 同步，以及 Phase 3 Loop (a) 远程隔离开发账号硬隔离 + 专用 GitHub App + 非 `agent/**` 分支锁定 Ruleset。
- **PR-0（`v3.0-prd`，T3 人工审批）**：更新本 PRD 与 [GOVERNANCE.md](GOVERNANCE.md)，确立 4 工作台、3 层质量选股器、方案 B 私有事件闭环与宏观/行业级事件数据底座。
- **PR-1（`v3.0-p1`，T1 数据与因子底座）**：
  1. **补齐长历史信用与宏观估值序列**：鉴于 ICE BofA 自 2026-04 起在 FRED 全站将 `HY_OAS`（`BAMLH0A0HYM2`）限制为近 3 年滚动窗口，保留 `HY_OAS` 只增不删并新增免费无截断 FRED `AAA10Y`（1986+）与纯域衍生 `BAA_AAA`（`BAA10Y - AAA10Y`，1986+ 信用质量利差）；新增免费 Shiller `SPX_CAPE` / `SPX_ERP`（严格 `monthly_next_15th` 因果滞后点时截断）入事件目录；
  2. 新增纯域板块/行业点时聚合基本面计算（`SECTOR_PE:*`、`SECTOR_DEBT_EQUITY:*`、`SECTOR_NET_DEBT_EBITDA:*`、`SECTOR_GROSS_MARGIN:*`，≥70% 覆盖门禁 + 幸存者偏差标注），并扩展 `EventSpec` 可选 `target_symbol`（默认 `SPX`，支持 `SMH`/`XLK` 等板块与行业 ETF，兼容现有 `v2.0` `spec_hash`）；
  3. 扩展 `domain/screener.py`：新增点时 `require_positive_net_income`（TTM 净利润 > 0）、营收增速/毛利率/估值上限过滤与 4 组选股器列字段；部署后在自托管节点全量补拉全底池 SEC EDGAR 财报与长历史宏观/估值序列。
- **PR-2（`v3.0-p2`，T2 4 工作台 Shell + `市场` 工作台）**：保留清爽浅色风格，将顶栏收拢为 4 核心工作台（根治窄屏重叠，保留旧路由跳转兼容），合并重构原 1–4 页为 `市场` 工作台（Hero + 4 二级 Tab）。
- **PR-3（`v3.0-p3`，T2 TV 风格 `选股器` Studio）**：上线 3 层质量选股器（4 套预设 + 多维筛选条 + 4 组列视图 + 右侧速览抽屉 + URL 状态分享 + 一键入观察池/跳估值台）。
- **PR-4（`v3.0-p4`，T2 `事件研究` Hub + 私有首轮试挖）**：重构 `/events` 为「生效事件雷达 + 目标标的（SPX/板块）历史触发标点图 & 历次收益明细 + Agent 假设族挖掘收件箱」，表单退居次级抽屉；部署后在私有侧围绕宏观风险/抄底与半导体等板块估值/杠杆方向跑出第一批真实 Protocol v2 试验记录。
- **PR-5（`v3.0-p5`，T1 `verify-tradingboard` 与门控单测）**：同步 `verify-tradingboard` 至 v3.0，并将 `control_tb.py` 隔离守卫与 `KNOWN_FULL_FLAGS` 漂移校验补入 `backend/tests/test_land_gate.py`。
- **PR-6（`v3.0-p6`，T1 退役 `/screener` Web UI，收口 3 核心工作台）**：将交互式选股器界面与个人预设交接至外部交易助手消费端，前端顶栏精简为 **3 核心工作台**（`市场` / `估值台` / `事件研究`，热键 `1–3`；`/screener` 与 `/momentum` 跳转 `/market`；`⌘K` 个股直达估值台），**100% 保留后端无头选股引擎**（`GET /api/screens/momentum`、`tb momentum scan`、`domain/momentum.py`、`domain/screener.py`），并同步 `docs/PRD.md`、`docs/GOVERNANCE.md` 与 `verify-tradingboard`。
- **v3.1 核心赛道 v2（`TB-S1`～`TB-S4`，面向 `/market` 板块子页签与外部只读契约）**：
  - **`TB-S1`（T1 纯域算法与离线核验）**：新增零 I/O 纯函数领域模块 `domain/constituent_tier.py`（`tier-v1` 双轴机构分层 + 中性「中军」资金锚 + 金融 SIC 分支与 Kleene 三值逻辑）、`domain/baskets.py`（`basket-v2` `Capped-CW` 截尾市值加权 + 横截面 `Median` + 反扭曲诊断与板块广度）、`domain/resilience.py`（`resilience-v1` 全市场统一 SPX 回调窗口 + Beta 无关相对修复率 `RR` + 谷底后补跌拦截），同步增量导出 `edgar_facts.operatingIncome` 并落盘两项离线历史核验（`docs/research/sectors-v2-calibration.md`）。
  - **`TB-S2`（T1/T2 17 行核心赛道宇宙与大单扩围）**：重构 `universe.py` 统一 17 行 `核心赛道`（拆 `PWR`，新增 `CYBER/QTUM/SPACE/RETAIL`，扩 `INDUSTRY_PROXY_MEMBERS`），扩展长桥大单抓取清单至全量篮子与核心成分，并排查补齐 SPX 股本缺口。
  - **`TB-S3`（T2 API / CLI 契约层）**：向后兼容扩展 `GET /api/screens/sectors`、`GET /api/screens/sector` 与 `tb snapshot sectors` 契约，补齐 `large_net_pct_dv` 与 `flow_coverage`，同步 `openapi.json` 与下游契约单测。
  - **`TB-S4`（T2 前端工作台 + 回归）**：升级 `SectorsPage.tsx`（17 行主表 + 5 胶囊筛选 + `Capped-CW/Median` 切换与情绪警报）与 `SectorDrawer.tsx`（全列排序 + 分层/中军角标 + 回调选股视图）。
- **v3.2 事件研究三子页与估值台客观估值锚点（`A0`–`A1`、`B0`–`B2`）**：
  - **`A0`–`A1`（已合入上线，PR #35 / #36）**：服务端四重 `409` `promote_check` 门控与冻结 OOS 快照隔离、5 档周期（`5 / 21 / 63 / 126 / 252`）现算独立轮次统计、`waiting_oos_pool` 实时两级 FDR 驱动，以及 `/events` 前端三子页分离（`实战雷达` / `晋升审核` / `研究实验室`）与人工二次确认闸门。
  - **`B0`（T3 文档对齐）**：对齐本 PRD 与 `docs/modules/valuation.md`，确立估值台「客观 5 年自身历史估值价格带 + 客观 `ValuationContext` 背景条 + 版本派生增量演进轴」边界，严禁主观买点价、资金乘数或内置新闻爬虫。
  - **`B1`（T1 纯域公式与缺陷修复）**：修复 `domain/valuation.py` `net_debt or 0.0` 缺失补零缺陷；新增纯函数 `multiple_price_bands()`（按商业模式分发、强周期抑制高峰低 PE 陷阱、同股本恒等式校验与 `independent_quarters`）及正向 FCF `growth/saas_capex` 门控 Reverse DCF 敏感性区间（含 SBC 调整与 3Y 营收 CAGR 预期差）。
  - **`B2`（T1/T2 估值台 UI、客观背景条与增量复审触发）**：新增遵守 `?as_of=` 的 `ValuationContext` 装配、新增 `filing_since_research`（`edgar_submissions` 新 10-Q/10-K 复审触发）、观察池表 5 年历史带分位列（≤7 列）、版本派生 `v1 → v2 → v3` 增量演进时间轴与历史带预填 What-If；外部私有 `trading-assistant` 承接增量重估工作流。
- **v3.3 声明式量化策略验证引擎与 `target_exposure/1` 只读契约（`v3.3-p0`～`v3.3-p4b`，详见 [modules/strategies.md](modules/strategies.md)）**：
  - **`v3.3-p0`（T3 人工审批范围）**：修订本 PRD、[GOVERNANCE.md](GOVERNANCE.md) 注册表并新增 [modules/strategies.md](modules/strategies.md)（含 `target_exposure/1` Draft 2020-12 Schema 草案），确立纯 Python 零 `numpy`、分红事实两段式全收益核算、`verify_core` 共享核与 3 工作台扩展边界。
  - **`v3.3-p1a`（T1 `verify_core` 纯重构）**：从 `domain/events_validation.py` 无行为变更抽离 `domain/verify_core.py`，锁定 `event_trials` 哈希链与裁决逐字节等价。
  - **`v3.3-p1b`（T1 分红事实与两段式全收益）**：Migration #19 `dividends` 表（Yahoo `events=div`，拆股联动重刷，零改动 `daily_bars`）、纯域 `domain/total_return.py`（隔夜旧权重 + 除息调高水位 + `US3M` Act/365 定盘计息 + `has_real_open` 校验）、`^SP500TR` 对账夹具与全局禁用 `adjclose` 守卫。
  - **`v3.3-p2a`（T1 策略规格、封闭原语与单引擎）**：`domain/strategy_spec.py`、`domain/strategy_primitives.py`（9 原语 + 10× 未来篡改负向单测）、`domain/strategy_engine.py`（Stage A/B 同权重算术摩擦与 Reality Gap 瀑布 + 止损状态机）。
  - **`v3.3-p2b`（T1 策略验证协议 v1 与不可篡改账本）**：`domain/strategy_validation.py`（分窗 Benchmark B、环形平移 + 条件 Spell-Shuffle、`max(p_shift, p_spell)` 两级 FDR、Politis-Romano 块自助 CI、Bartlett 核 Lo(2002)、`event_ref` 血缘试次与新鲜尾 OOS、诚实非矛盾 OOS、逐轮危机解剖表）与 Migration #20 `strategies` / 4 触发器 `strategy_trials` 哈希链账本。
  - **`v3.3-p3`（T1/T2 API、只读 CLI 与 `target_exposure/1` 契约）**：`screens/strategies.py`、四重 409 晋升锁、`GET /api/strategies/{id}/signal`、`tb strategy {backtest,signal}`（`cli.data == http_body` 逐字节等价、`complete=false → sleeve_exposure=null, actionable=false`）及 `openapi.json` / `CONTRACT_CHANGELOG.md` 同步。
  - **`v3.3-p4a`（T2 前端子页签）** 与 **`v3.3-p4b`（T1 `verify-tradingboard` 同步）**：在 `/events?view=strategies` 上线策略验证工作区（不增第 4 顶层工作台），随后同步 `verify-tradingboard` 端到端孤立库验收。

## 全局决定与明确不做

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 仅美股：SP500 + 科技细分篮子个股（~530 只）、公开指数/板块/行业 ETF、期权隐含波动率指数，以及看板、事件与策略验证所需的宏观/估值/分红/期货/美债/外汇公开序列（v3.3 策略可晋升宇宙限定公开可交易 ETF 池 `N ≤ 50`，不可交易指数与未验点时单股默认禁晋升） |
| 数据节奏与部署 | 开盘前基于上一完整交易日收盘数据运行；自托管单用户运行（仅回环监听 `127.0.0.1:4200`）；外部历史源一律只读（SQLite `mode=ro`） |
| 明确不做 | 个人持仓管理、IBKR/券商同步、个人仓位纪律/现金下限/双穿透风控、主观买点价/择时交易信号（`buy_zone`）/主观资金流估值乘数（`flow_regime_adj`）、自由表达式 AST 或遗传编程（GP）自动因子挖掘、机器学习模型训练与 500+ 股票横截面自动选股、加密货币/盘口队列撮合/日内高频/期权定价回测、自动下单、后台无人值守调用 LLM 或无人值守实盘循环、自动晋级事件/策略、每日全量重写估值档案、在公仓提交私有事件/策略或个人观察池种子、暗色主题重做、新闻爬虫、手画线、多用户 SaaS |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard`）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构独立盲审与分层放行（T1 强制人工哈希签字 `land <branch> <patch-id8>`）。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
