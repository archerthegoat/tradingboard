# 声明式事件流回测引擎与总览提示（`TB-P4`）

## 用户结果

开盘前，除趋势 / 广度 / 波动 / 信用四维客观灯号外，用户可以用声明式规则将多个已有宏观、风险渠道或板块点时读数组合为「事件」（全部条件同时成立才触发），先用全历史日线进行严格的防前瞻回测与硬门槛检验，再仅把通过硬门槛的事件挂出到页 1（总览）作为客观状态提示。

本模块完全独立于 1.0 冻结的结构回测（`domain/backtest.py` 与 `backtest_runs` 表），绝不自动搜索参数、绝不输出「买入 / 卖出」下单指令、绝不改动现有三渠道风险结论或个人仓位/现金下限。

## 核心规则（`EVENTS_VERSION = "v2.1"`，Protocol v2）

### 1. 读数目录、`events_eligible` 白名单与点时约束

事件条件只能引用系统白名单内、满足长历史且不重估的稳定读数键（不引入自由公式拼接）：

| 类别 | 可用键 | 说明与点时口径 |
| --- | --- | --- |
| 市场日线 / 宏观 / 估值序列（`events_eligible = true`） | `SPX`、`NDX`、`DJI`、`RUT`、`IWM`、`RSP`、`VIX`、`VIX_RATIO`、`RUT_NDX`、`DXY`、`USDJPY`、`MOVE`、`HY_OAS`（FRED 仅保留近 3 年滚动窗口）、`BAA10Y`（**T+1 因果滞后**，1986+ 投资级信用利差）、`AAA10Y`（**T+1**，1986+）、`BAA_AAA`（**T+1**，1986+ `BAA10Y - AAA10Y` 信用质量利差）、`HYG_IEF`、`SPX_CAPE`（月频 Shiller CAPE，`monthly_next_15th` 因果滞后，1881+）、`SPX_ERP`（**T+1**，`100/CAPE - REAL10Y` 席勒超额收益）、`REAL10Y`、`US3M`、`US2Y`、`US10Y`、`US30Y`、`CURVE`、`CURVE_2Y`、`GOLD`、`SILVER`、`COPPER`、`WTI`、`COPPER_GOLD`、`RSP_EXCESS`、`SMH_EXCESS`、`XLK_EXCESS`、`XLI_EXCESS`、`DJI_EXCESS`、`VIX9D`、`VIX3M`、`VIX6M`、`VXN`、`SKEW` | 每日只取 `available_on(obs_date) <= d` 的已观测点（`BAA10Y`/`AAA10Y`/`BAA_AAA`/`SPX_ERP` 强制 T+1，`SPX_CAPE` 强制次月 15 日及之后首个 NYSE 交易日可用，杜绝盘前/月中/CPI 偷看）；历史回放滞后上限为日度 `5`、周度 `14`、月度 `80` 个自然日，超限即 `insufficient_data` |
| 风险渠道与规则档位 | `CHANNEL_TREND`、`CHANNEL_VOLATILITY`、`CHANNEL_CREDIT`、`STATE_SPX`、`STATE_VIX`、`STATE_VIX_RATIO`、`STATE_MOVE`、`STATE_HY_OAS`、`STATE_HYG_IEF`、`STATE_USDJPY` | 复用 `domain/risk.py` 点时回放状态（`normal` / `alert` / `high`）；`unknown` 视为 `insufficient_data`。在历史回测重放中，当 `2010` 年前主信用读数（`HY_OAS`/`HYG_IEF`）均为 `unknown` 时，仅限 `/events` 由 `domain/events.py:fill_credit_channel_with_baa10y` 按 FRED **T+1 因果滞后**与 5 日新鲜度上限将 `BAA10Y` 映射为二态信用状态（`>= 2.75%` 为 `high`，否则 `normal`），2010–2026 及总览实时 `RISK_VERSION = "v2"` 灯号零改动 |
| 板块动量点时读数 | `SECTOR_REL_1M:<SYM>`、`SECTOR_REL_3M:<SYM>`、`SECTOR_RVOL_5D:<SYM>`（`<SYM>` 覆盖 `universe.SECTOR_ETFS`：11 个 XL、9 个直连科技/行业 ETF 与 5 个风格 ETF `QQQ/IWM/RSP/MTUM/USMV`，不含 4 个自建等权篮子） | 逐日基于截至当日的日线相对 `SPY` 重算（复用 `domain/sectors.py` 公式），**绝不使用最新一日快照回填历史** |
| 板块/行业聚合基本面（v3.0，纯域 `domain/sector_fundamentals.py`） | `SECTOR_PE:<SYM>`（市值加总/TTM 净利润加总）、`SECTOR_DEBT_EQUITY:<SYM>`（总负债/总股东权益）、`SECTOR_NET_DEBT_EBITDA:<SYM>`（净债务/TTM EBITDA）、`SECTOR_GROSS_MARGIN:<SYM>`（TTM 毛利/TTM 营收 %）；`<SYM>` 覆盖 11 个 `XL*`、行业代理（`SMH` 半导体、`IGV` 软件、`ITA` 航空国防）与 4 个科技篮子（`MEM`/`OPTX`/`SERV`/`AIDC`） | 仅按需懒计算；严格 `filed <= d` 与 210 天财务新鲜度、ASC 260 拆股口径对齐；强制 **≥70% 成分覆盖率门禁**与分母 `> 0` 守卫，不足即当日置缺；回测报告自动追加幸存者偏差披露警告 |

**硬性禁止进入 `/events` 回测的序列（`events_eligible = false`，校验期直接 `ValueError` / HTTP `422` 拒收）**：
- **纯描述性货币市场 / 联储资产负债表管道序列**：`SOFR`、`IORB`、`IOER`、`RPONTSYD`、`RRPONTSYD`、`WRESBAL`、`WALCL`、`WDTGAL`（短历史或制度切换，且无稳健股票预测效力）；
- **每周全历史重估的芝加哥联储金融条件/杠杆指数**：`NFCI`、`ANFCI`、`NFCILEVERAGE`（无 ALFRED vintage 不可用于历史回测）；
- **周度 CFTC 期货持仓**：`cot_snapshots` / `COT_*`（仅作总览/快照描述性现状展示，周二持仓/周五发布→周一交易日可用，禁止作为历史回测输入）。

### 2. 六种点时条件原语（严格零未来函数）

所有条件均为 `AND` 组合；任一条件数据不足，当日事件即判定为 `insufficient_data`（既不算触发，也不混入对照桶）：

1. **`percentile`**：当日观测值在过去 `window`（`≥ 2`）个观测中的对称中位秩百分位 `[0, 100]`：
   `(count(x < v) + (count(x == v) - 1) / 2) / (window - 1) * 100`；样本不足 `window` 时返回 `insufficient_data`。支持 `gt` / `ge` / `lt` / `le`。
2. **`change`**：过去 `window`（`≥ 1`）个观测的变化（`mode="pct"` 为百分比涨跌，`mode="diff"` 为差值）；需要至少 `window + 1` 个观测，百分比基数为 `0` 时返回 `insufficient_data`。
3. **`drawdown_from_high`**：当日值相对过去 `window`（`≥ 2`）个观测最高值的回撤百分比 `(v / max - 1) * 100`（`≤ 0`）；最高值 `≤ 0` 或样本不足 `window` 时返回 `insufficient_data`。
4. **`value`**：当日最新观测值直接与 `threshold` 比较（`gt` / `ge` / `lt` / `le`）。
5. **`channel_state`**：风险渠道或规则读数状态等于 / 不等于目标档位（`is` / `is_not` vs `normal` / `alert` / `high`）；`unknown` 返回 `insufficient_data`。
6. **`event_ref`**：引用同一规格中另一事件的当日成立与否（`is_true` / `is_false`）；若被引用事件为 `insufficient_data`，则当前条件亦为 `insufficient_data`；循环引用直接抛出 `ValueError`。

### 3. 前瞻回测、量化检验协议 v2 与只增不改试验账本（防数据窥探与过拟合）

- **目标标的扩展（`target_symbol`，v3.0 向后兼容）**：`EventSpec` 支持可选 `target_symbol`（默认 `"SPX"`，允许范围见 `universe.EVENT_TARGET_SYMBOLS`，覆盖大盘指数、`XL*`、行业/主题 ETF 如 `SMH`/`XLK` 与科技篮子）。当 `target_symbol == "SPX"` 时，规范语义字典省略该键以保证既有 `v2.0` `spec_hash` 逐字节不变；当指定非 `SPX` 标的时，前瞻收益、回撤、Protocol v2 检验、`spec_hash` 与 `data_fingerprint` 均严格围绕该目标标的日线计算，并与 `±20%` 参数高原变体保持一致。
- **前瞻口径**：与 `domain/risk.py` 的 `forward_stats` 完全一致：
  - 信号日 `i`（仅统计后续存在完整 `h` 个交易日且 `close[i] > 0` 的日子）；
  - `return_pct = (close[i + h] / close[i] - 1) * 100`；
  - `drawdown_pct = (min(close[i : i + h + 1]) / close[i] - 1) * 100`；
  - 统一输出 **`5` / `21` / `63` 交易日**三个前瞻窗口的样本数、胜率（`return > 0` 占比）、收益中位数、收益均值、回撤中位数与最大单窗口回撤（`max_drawdown_pct`），同时列出 **触发日（triggered）**、**对照日（control）** 与 **无条件全样本（unconditional）** 三组数据。
- **对照组模式（`control_mode`）**：
  - `non_triggered`（默认）：当日所有判定为 `not_triggered` 的有效交易日；
  - `condition_subset`：指定基础条件 `control_condition_index` 成立、但完整事件未触发的交易日（回答“同样跌深但其他条件不配合”的对比）。
- **基础硬门槛底线（定义期校验，只允许更严，不允许放宽）**：
  - 主核对窗口 `primary_horizon >= 63`（默认 `63` 日）；
  - 描述性统计 `min_samples >= 100`、`min_independent_episodes >= 4`、`min_spread_pp >= 1.5` 个百分点；
  - 提示语 `prompt_active` / `prompt_inactive` 必须为客观状态描述，禁止包含下单指令词（如 `买入`、`卖出`、`加仓`、`清仓`、`做多`、`做空`）。
- **Protocol v2 专业量化验证协议（`domain/events_validation.py` + `domain/events.py`）**：
  - **封存最终 OOS 隔离**：全局固定切分 **`FINAL_OOS_START = "2022-12-01"`**，Dev 区间严格截断于 `< 2022-12-01` 并保留末尾 `DEFAULT_EMBARGO_DAYS = 21` 个交易日 Embargo（加完整 `primary_horizon` 前瞻窗口清洗）；只读 `tb event-backtest` 与 `POST /api/events/{id}/backtest` 均强制 `mode = "descriptive"`（严格 `< 2022-12-01`、不写账本、隐藏稳健性闸门/逐轮超额/置换 p 值与 OOS，显著收紧免费 OOS 与置换预言机路径；描述性回测仍返回 Dev 汇总统计）。
  - **聚类独立事件 & 状态格子增量检验**：按相邻触发间隔 `>= primary_horizon` 抽取聚类起始日（Dev 底线 **`>= 8` 轮**，同向率 **`>= 65%`**）；按 `(CHANNEL_TREND, CHANNEL_CREDIT)` 联合状态格子（每格对照日 `>= 252` 且 `>= 4` 个非重叠窗口）扣除状态条件期望并计算超额均值（底线 `>= 1.5 pp`），杜绝把已有三渠道风险灯号包装成“新事件”。
  - **Stars-and-Bars 自适应置换检验**：在合格控制池内精确保持 `K` 个非重叠窗口与 `primary_horizon` 间距，确定性种子 `SHA256(spec_hash ^ data_fingerprint)`，基础 `B = 5,000` 次置换，当 `p < 0.01` 时自适应加跑至 `B = 20,000` 次（`p <= 0.10`）。
  - **4 项 Dev 稳健性闸门**：3 折清洗滚动 Walk-Forward（至少 `2/3` 折同向为正，每折排除跨越边界的起始日与清洗期）、留一事件与单轮贡献 `<= 40%` 上限、固定危机剔除（`DOTCOM_2000` / `GFC_2008` / `COVID_2020` / `RATE_SHOCK_2022`，凡覆盖危机剔除后仍须同向为正且剩余 `>= 6` 轮）、`±20%` 参数高原稳定（分位阈值尾对称扰动，零/近零阈值采用 `±0.20 × Dev_std` 加性扰动，所有扰动至少保留原超额 50% 且 `>= max(4, K//2)` 轮）。
  - **两级分层 FDR + 封存 OOS 晋升**：先对全账本所有假设族执行族级 Simes 聚合 + Benjamini–Hochberg（`q <= 0.10`），再对过关假设族执行 Benjamini–Bogomolov 族内选择性 BH（`alpha * R / M`）；仅当 Dev 与两级 FDR 全部通过且该族累计 OOS 查看次数 **`<= 3`** 时，才使用严格 Dev 拟合的基准揭封并评估 Final OOS（要求 OOS 独立轮次 `>= 2`、超额均值 `> 0` 且胜率 `>= 50%`；超过 3 次查看直接短路标为污染 `fail_oos`，不泄露 OOS 读数）。
  - **只增不改防篡改检测 `event_trials` 哈希链账本（Migration #18）**：所有 `explore` / `promote_check` 试验必须由服务端在单个 `BEGIN IMMEDIATE` 事务中计算并追加写入 `event_trials`（忽略客户端提交的任意 `p_value` / `verdict` / `dev_pass`）；表级 `CHECK` 约束绑定 `p_value ∈ [0, 1]`、`oos_peek_count >= 0` 与 `promotable` 前置状态，4 个 SQLite 触发器禁止 `UPDATE`、`DELETE`、`INSERT OR REPLACE`、显式主键/错链写入及同一 `spec_hash` 跨假设族漂移；每行绑定前序 `prev_row_hash` 生成 SHA-256 `row_hash`，`verify_event_trial_chain` 逐项核验 4 个触发器精确定义 SQL、主键连续性与 `sqlite_sequence` 尾截断检测、哈希链、行与 `report_json` 一致性以及按版本隔离重放的 `is_first_for_hash` / 两级 FDR（`v2.0` 留档，`v2.1` 独立起算 `fdr_m`）与**全版本全局累计**的 `oos_peek_count` / `spec_hash -> hypothesis_family` 不可变绑定（确保版本升级绝不重置封存 OOS 查看次数）；同版本内同 `spec_hash` 重复运行记为 `is_first_for_hash = 0`（不重复计入 `M` / `n_specs`）；每假设族最多晋升与挂出 **1 个** `v2.1` 规格。

### 4. 总览页挂出与数据未齐规则

- **与回测共享同一判定函数**：`GET /api/screens/market` 与 `tb snapshot market` 通过 `domain.events.evaluate_live_prompt(...)` 逐条计算已挂出事件；浏览器不自算触发状态。
- **账本与哈希链防绕过**：`POST /api/events/{id}/publish` 在单个 `BEGIN IMMEDIATE` 事务内严格校验 `event_trials` 哈希链与触发器完好、无 `event_ref` 子事件版本漂移、账本中存在匹配当前规范 `spec_hash` 的 `v2.1` `promotable` 记录且同假设族无其他已挂出规格，否则返回 `HTTP 409 Conflict`。单跑 `POST /api/events/{id}/backtest` 绝不解锁挂出。修改事件并创建新版本时，旧版本及依赖该事件的已挂出复合事件自动摘下（`unpublished`），绝不沿用旧通过结论。
- **历史 `v1.1` 平滑兼容**：升级前已挂出的 `v1.1` 事件在页 1 总览与 `/events` 中保持只读可读（并标注 `v1.1`；对其执行描述性回测或未晋升的 `v2.1` 探索试验不会覆盖其 `v1.1` 报告或破坏总览展示），但任何新挂出或重新挂出必须通过 `v2.1` 晋升账本。
- **数据未齐诚实降级**：任意日度引用读数截止日早于最新 `SPX` 交易日（或周度读数滞后超 14 自然日，或引用渠道/条件数据不足）时，总览页强制返回 `status = "data_incomplete"` 与 `"数据未齐"`，绝不伪造触发。

## 入口与接口

| 入口 | 作用 |
| --- | --- |
| `tb event-backtest --spec <file.json> [--as-of YYYY-MM-DD] [--legacy-panel <dir>] [--legacy-workstation <db>] [--format json\|md] [--db <path>]` | 只读运行 Dev 描述性事件流回测（强制 `< 2022-12-01`、`mode = "descriptive"`，不输出置换 p 值与 OOS）；绝不写库 |
| `tb legacy check [--dir <path>] [--panel <path>] [--workstation <path>] [--format json\|md]` | 严格只读（SQLite `mode=ro`）核查本地可选历史源（`data/legacy/` 或显式参数/环境变量）的覆盖率、日期范围、重叠一致性与可读性；绝不写入源目录 |
| `GET /api/events` | 列出所有事件版本（附 `spec_hash`、`protocol_version`、`hypothesis_family`、`promotable_trial_id`、`latest_trial`、`fdr_warning`）及可用读数目录 |
| `POST /api/events` | 保存新草稿版本（同 `key` 若有旧挂出版本自动摘下并级联摘下依赖事件） |
| `GET /api/events/trials` | 查询只增不改试验账本、哈希链与触发器完整性状态（`chain_valid` / `chain_errors`）及实时两级 Simes + BH 假设族汇总；支持可选 `?events_version=`（默认当前 `"v2.1"`，传 `"all"` 返回全版本只读审计日志） |
| `POST /api/events/trials` | 服务端原子计算 Protocol v2 `explore` 或 `promote_check` 并追加哈希链账本（忽略客户端提交的统计/结论，防跨族漂移与超额查看） |
| `POST /api/events/{id}/backtest` | Dev 描述性点时回测（强制 `< 2022-12-01`，不跑置换/OOS、不写 `event_trials`） |
| `POST /api/events/{id}/publish` | 仅当哈希链完好、无引用漂移、账本存在匹配 `v2.1` `promotable` 记录且同族无冲突时挂出并刷新市场页缓存；否则 `409` |
| `POST /api/events/{id}/unpublish` | 摘下提示（保留版本、回测报告与只增不改试验账本）并刷新市场页缓存 |
| `GET /api/screens/market`（`event_prompts`） | 返回所有已挂出事件在最新交易日的实时判定结果（校验 `v2.1` 账本与哈希链，同时只读保留已挂出历史 `v1.1`），渲染于页 1 总览（点击事件卡直达 `/events?key=<KEY>`） |
| Web UI `/events`（事件实验室，热键 `7`） | 声明式规则表单（锁定硬门槛底线与禁词校验）、Protocol v2 记分卡（假设族输入、探索试验、晋升检验、4 项稳健性闸门与封存 OOS 面板）、只增不改「试验账本」Tab 与一键挂出/撤下 |

## 数据

- `events`（`backend/app/db.py` Migration #13）：字段 `id`、`key`、`version`、`status`（`draft` / `backtested` / `published` / `unpublished`）、`definition`（JSON）、`report`（JSON，可空）、`updated_at`，唯一约束 `(key, version)`。每日刷新不写该表。
- `event_trials`（`backend/app/db.py` Migration #18）：只增不改试验账本，记录 `spec_hash`、`hypothesis_family`、`mode`、`actor`、`data_fingerprint`、Dev/OOS 统计、`p_value`、`perm_seed`、`is_first_for_hash`、FDR/OOS 状态、`oos_peek_count`、`verdict`、`report_json`、`prev_row_hash`、`row_hash`；配表级 `CHECK` 约束与 4 个 SQLite 触发器（`trg_event_trials_no_update`、`trg_event_trials_no_delete`、`trg_event_trials_family_immutable`、`trg_event_trials_append_only_insert`）。
- 只读消费 `daily_bars`、`series_points`；可选历史源只读打开（`mode=ro`）。

## 完成标准

- `domain/events.py` 与 `domain/events_validation.py` 零 I/O、零 `pandas`/`numpy`、符合 `BARE_IF_LIMIT = 0`。
- 6 种条件原语 + 板块点时读数 + 复合 `event_ref` 均具备随机/关键日截断与未来篡改负向防前瞻单测。
- Protocol v2 量化验证核心（聚类独立轮次、状态格子增量基线、Stars-and-Bars 置换、3 折清洗 Walk-Forward、留一事件/危机剔除、`±20%` 参数高原、两级 Simes+BH+BB FDR、封存 OOS 与 ≤3 次查看防污染）与不可篡改 `event_trials` 账本（触发器、哈希链、客户端伪造统计忽略、重复运行去重、跨族 409、无 `promotable` 禁挂出 409）具备完备离线确定性单测。
- `tb event-backtest --spec` 与 `POST /api/events/{id}/backtest` 严格截断 `< 2022-12-01` 且在 10× OOS 价格篡改下输出逐字节一致；`tb legacy check` 在 `0o555` 只读源目录上零写入通过。
- 页 1 总览正确渲染 `triggered` / `not_triggered` / `data_incomplete` 与空状态，不修改既有 `EventPrompt` / `tb.market.v1.schema.json` 契约，且不影响既有三渠道态度。
