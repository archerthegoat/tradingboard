# 声明式事件流回测引擎与总览提示（`TB-P4`）

## 用户结果

开盘前，除趋势 / 广度 / 波动 / 信用四维客观灯号外，用户可以用声明式规则将多个已有宏观、风险渠道或板块点时读数组合为「事件」（全部条件同时成立才触发），先用全历史日线进行严格的防前瞻回测与硬门槛检验，再仅把通过硬门槛的事件挂出到页 1（总览）作为客观状态提示。

本模块完全独立于 1.0 冻结的结构回测（`domain/backtest.py` 与 `backtest_runs` 表），绝不自动搜索参数、绝不输出「买入 / 卖出」下单指令、绝不改动现有三渠道风险结论或个人仓位/现金下限。

## 核心规则（`EVENTS_VERSION = "v1.1"`）

### 1. 读数目录、`events_eligible` 白名单与点时约束

事件条件只能引用系统白名单内、满足长历史且不重估的稳定读数键（不引入自由公式拼接）：

| 类别 | 可用键 | 说明与点时口径 |
| --- | --- | --- |
| 市场日线 / 宏观序列（`events_eligible = true`） | `SPX`、`NDX`、`DJI`、`RUT`、`IWM`、`RSP`、`VIX`、`VIX_RATIO`、`RUT_NDX`、`DXY`、`USDJPY`、`MOVE`、`HY_OAS`、`BAA10Y`（**T+1 因果滞后**，1986+ 投资级信用利差）、`HYG_IEF`、`REAL10Y`、`US3M`、`US2Y`、`US10Y`、`US30Y`、`CURVE`、`CURVE_2Y`、`GOLD`、`SILVER`、`COPPER`、`WTI`、`COPPER_GOLD`、`RSP_EXCESS`、`SMH_EXCESS`、`XLK_EXCESS`、`XLI_EXCESS`、`DJI_EXCESS`、`VIX9D`、`VIX3M`、`VIX6M`、`VXN`、`SKEW` | 每日只取 `available_on(obs_date) <= d` 的已观测点（`BAA10Y` 等 T+1 宏观序列强制次交易日才可见，杜绝盘前/当日偷看）；历史回放中滞后上限为日度 `5` 个自然日、周度 `14` 个自然日，超限即 `insufficient_data` |
| 风险渠道与规则档位 | `CHANNEL_TREND`、`CHANNEL_VOLATILITY`、`CHANNEL_CREDIT`、`STATE_SPX`、`STATE_VIX`、`STATE_VIX_RATIO`、`STATE_MOVE`、`STATE_HY_OAS`、`STATE_HYG_IEF`、`STATE_USDJPY` | 复用 `domain/risk.py` 点时回放状态（`normal` / `alert` / `high`）；`unknown` 视为 `insufficient_data` |
| 板块点时读数 | `SECTOR_REL_1M:<SYM>`、`SECTOR_REL_3M:<SYM>`、`SECTOR_RVOL_5D:<SYM>`（`<SYM>` 覆盖 `universe.SECTOR_ETFS`：11 个 XL、9 个直连科技/行业 ETF 与 5 个风格 ETF `QQQ/IWM/RSP/MTUM/USMV`，不含 4 个自建等权篮子） | 逐日基于截至当日的日线相对 `SPY` 重算（复用 `domain/sectors.py` 公式），**绝不使用最新一日快照回填历史** |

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

### 3. 前瞻回测与硬门槛（防过拟合）

- **前瞻口径**：与 `domain/risk.py` 的 `forward_stats` 完全一致：
  - 信号日 `i`（仅统计后续存在完整 `h` 个交易日且 `close[i] > 0` 的日子）；
  - `return_pct = (close[i + h] / close[i] - 1) * 100`；
  - `drawdown_pct = (min(close[i : i + h + 1]) / close[i] - 1) * 100`；
  - 统一输出 **`5` / `21` / `63` 交易日**三个前瞻窗口的样本数、胜率（`return > 0` 占比）、收益中位数、收益均值、回撤中位数与最大单窗口回撤（`max_drawdown_pct`），同时列出 **触发日（triggered）**、**对照日（control）** 与 **无条件全样本（unconditional）** 三组数据。
- **对照组模式（`control_mode`）**：
  - `non_triggered`（默认）：当日所有判定为 `not_triggered` 的有效交易日；
  - `condition_subset`：指定基础条件 `control_condition_index` 成立、但完整事件未触发的交易日（回答“同样跌深但其他条件不配合”的对比）。
- **默认硬门槛（只允许更严，不允许放宽）**：
  - 主核对窗口 `primary_horizon >= 63`（默认 `63` 日；`21` 日通过但 `63` 日不通过仍判不通过）；
  - 完整 `primary_horizon` 窗口触发样本量 `min_samples >= 100`（默认 `100`）；
  - **独立事件轮次 `min_independent_episodes >= 4`**（默认 `4`；任意两轮独立事件至少间隔 `primary_horizon` 个交易日，防止单次危机连触发 100+ 天伪造样本量；不可被 spec 放宽；历史旧版 `v1.0` 报告缺少 `observed_episodes` 时禁止挂出）；
  - 触发组与对照组在主指标（`return` 或 `drawdown`）上的中位数差值 `min_spread_pp >= 1.5` 个百分点且方向与 `direction`（`better` / `worse`）一致；
  - 显式输出 **独立事件轮次数（`independent_episodes` / `gate.observed_episodes`）**、过拟合/短样本告警（`overfitting_warnings`，`< 5` 轮仍输出聚集风险提示），以及声明式 **失效条件（`invalidation_conditions`）**。
- **提示语边界**：`prompt_active` 与 `prompt_inactive` 必须为客观状态描述，禁止包含下单指令词（如 `买入`、`卖出`、`加仓`、`清仓`、`做多`、`做空`）。

### 4. 总览页挂出与数据未齐规则

- **与回测共享同一判定函数**：`GET /api/screens/market` 与 `tb snapshot market` 通过 `domain.events.evaluate_live_prompt(...)` 逐条计算已挂出事件；浏览器不自算触发状态。
- **硬门槛防绕过**：`POST /api/events/{id}/publish` 严格校验事件状态为 `backtested` 且回测报告 `gate.passed == true`（且满足硬门槛底线），否则返回 `HTTP 409 Conflict`。修改事件并创建新版本时，旧版本自动摘下（`unpublished`），绝不沿用旧通过结论。
- **数据未齐诚实降级**：任意日度引用读数截止日早于最新 `SPX` 交易日（或周度读数滞后超 14 自然日，或引用渠道/条件数据不足）时，总览页强制返回 `status = "data_incomplete"` 与 `"数据未齐"`，绝不伪造触发。

## 入口与接口

| 入口 | 作用 |
| --- | --- |
| `tb event-backtest --spec <file.json> [--as-of YYYY-MM-DD] [--legacy-panel <dir>] [--legacy-workstation <db>] [--format json\|md] [--db <path>]` | 只读运行声明式事件流回测，输出标准信封（样本量、区间、5/21/63 日收益/胜率/回撤、对照、硬门槛结论、过拟合提示与失效条件）；绝不写库 |
| `tb legacy check [--dir <path>] [--panel <path>] [--workstation <path>] [--format json\|md]` | 严格只读（SQLite `mode=ro`）核查本地可选历史源（`data/legacy/` 或显式参数/环境变量）的覆盖率、日期范围、重叠一致性与可读性；绝不写入源目录 |
| `GET /api/events` | 列出所有事件版本及可用读数目录 |
| `POST /api/events` | 保存新草稿版本（同 `key` 若有旧挂出版本自动摘下） |
| `POST /api/events/{id}/backtest` | 同步执行全历史点时回测并写入该版本报告 |
| `POST /api/events/{id}/publish` | 仅当 `gate.passed == true` 时挂出并刷新市场页缓存；否则 `409` |
| `POST /api/events/{id}/unpublish` | 摘下提示（保留版本与历史回测报告）并刷新市场页缓存 |
| `GET /api/screens/market`（`event_prompts`） | 返回所有已挂出事件在最新交易日的实时判定结果，渲染于页 1 总览（点击事件卡可直达 `/events?key=<KEY>`） |
| Web UI `/events`（事件实验室，热键 `7`） | 声明式规则表单（锁定硬门槛底线与禁词校验）、突出独立触发段与过拟合警示的回测记分卡、一键挂出/撤下与版本历史 |

## 数据

- 新增表 `events`（`backend/app/db.py` Migration #13）：字段 `id`、`key`、`version`、`status`（`draft` / `backtested` / `published` / `unpublished`）、`definition`（JSON）、`report`（JSON，可空）、`updated_at`，唯一约束 `(key, version)`。每日刷新不写该表。
- 只读消费 `daily_bars`、`series_points`；可选历史源只读打开（`mode=ro`）。

## 完成标准

- `domain/events.py` 零 I/O、零 `pandas`/`numpy`、符合 `BARE_IF_LIMIT = 0`。
- 6 种条件原语 + 板块点时读数 + 复合 `event_ref` 均具备随机/关键日截断与未来篡改负向防前瞻单测。
- 硬门槛底线（`min_samples >= 100`、`min_independent_episodes >= 4`、`min_spread_pp >= 1.5`、`primary_horizon >= 63`）与 `events_eligible` 序列白名单在定义校验、回测报告、CLI、`publish` `409` 拦截与 UI 表单多层一致生效。
- `tb event-backtest --spec` 运行前后数据库逐行一致；`tb legacy check` 在 `0o555` 只读源目录上零写入通过。
- 页 1 总览正确渲染 `triggered` / `not_triggered` / `data_incomplete` 与空状态，且不影响既有三渠道态度。
