# 标准 CLI（`tb`）

## 用户结果

外部消费工作区（交易助手、内容复盘端）或任何第三方用户，不开浏览器、不起后端服务，一条命令拿到市场与板块的只读客观快照与动量榜扫描结果：结构化 JSON 供程序与 LLM 读取，Markdown 供人工直读。每份输出都带统一信封，写明数据截止日、生成时间与缺数告警，消费端据此判断能不能用、缺了什么。

CLI 只包装已有页面的读取逻辑，不另算一遍；不输出 1.0 市场页遗留的个人现金下限（`tiers.py` 的 `cash_floor` 与含现金下限的 `sentence`），见 [GOVERNANCE.md](../GOVERNANCE.md) §1.1。

## 页面 / 入口

| 入口 | 说明 |
| --- | --- |
| `tb snapshot market [--format json\|md] [--db <path>]` | 市场快照：客观态度、风险结论、三渠道、与上一交易日的变化、同类结论的 21 / 63 日历史前瞻、确定性 `plumbing` 描述性管道摘要（`funding_state` / `SOFR−IORB` / SRF / RRP / 准备金 / `BAA10Y` / `ANFCI` / `NFCILEVERAGE`，`evidence_status: "descriptive_only"`, `predictive_validity: "NO-GO"`）、全部读数、XL 板块条、期货持仓拥挤度（周二持仓/周五发布→周一可用，纯描述） |
| `tb snapshot sectors [--format json\|md] [--db <path>]` | 板块快照：标准 11 + 17 个核心赛道（含 9 个自建篮子）+ 风格的相对强弱、趋势、回撤、相对成交量、大单净额、RRG 象限与轨迹 |
| `tb snapshot volatility [--format json\|md] [--db <path>]` | 波动/信用/期权 IV 曲线与管道快照：CBOE 6 条期权 IV 曲线与 1Y/5Y 分位、期限结构倒挂判定、SPX GEX 诚实扩展槽、信用与流动性读数（含 `SOFR`）、核心指数 ETF（`SPY/QQQ/IWM/RSP/HYG/TLT`）盘中大单/主动流向代理，以及 `funding_credit_leverage` 管道上下文摘要（不含重型历史点列） |
| `tb snapshot breadth [--format json\|md] [--db <path>] [--as-of <YYYY-MM-DD>]` | 市场广度与结构快照：SP500 内部广度（`20EMA/50MA/200MA` 占比、52 周净新高，强制 ≥95% 成分覆盖率门禁与幸存者偏差声明）、`SPY/QQQ/IWM/RSP`、大小盘等权背离与进攻/防守比 |
| `tb snapshot holdings [--format json\|md] [--db <path>] [--etf <SYM1,SYM2>]` | 公开 ETF 成分权重只读快照导出（带 `as_of`、权重和与 Top-N 部分快照提示，**不含任何个人持仓权重**） |
| `tb momentum scan [--format json\|md] [--db <path>] [--sector-scope all\|strong_xl\|strong_themes\|strong_any] [--only-pullback] [--sector <代码>] [--top <N>] [--as-of <YYYY-MM-DD>] [v4/v5 阈值与卫生参数]` | 动量榜（v4 评分 + 机构级 Screener v5 + 周度增量发现）：中期波段质量动量（63 / 126 / 252 日对数回归斜率 × $R^2$ ÷ $\sqrt{\text{下行波动}}$，1%/99% 缩尾与二次标准化，满 253 日准入），支持点时市值、年化波动/跳空/ATR 上限、SEC 点时营收与正现金流、参数化板块/子行业排除、单板块席位上限、`weekly_delta` 周度增量变化与按需 `valuation_brief`（规则见 [momentum](momentum.md)） |
| `tb valuation facts [--format json\|md] [--db <path>] [--symbols <A,B>] [--symbols-file <path>] [--model-override <SYM=cycle>] [--as-of <YYYY-MM-DD>]` | 无状态估值事实（规则 v2.0）：4 类商业模式估值倍数与 5 年分位、强周期高峰低 PE 陷阱标红、近 4 季财务质检、30/90 天 EPS 修正与财报倒计时（支持 `--symbols-file` 读取 `.local/` 观察池，详见 [valuation](valuation.md)） |
| `tb valuation calc --spec <file.json> [--format json\|md] [--db <path>] [--as-of <YYYY-MM-DD>]` | 纯函数无状态估值情景与 3×3 敏感性反算（支持 `forward_pe` / `pb` / `ev_sales` / `ev_ebitda` / `faded_dcf`，纯参数 JSON 可完全离线无库运行，绝不落盘） |
| `tb valuation dossier {list\|get <SYM>\|history <SYM>\|validate --file <path>} [--format json\|md] [--db <path>] [--as-of <YYYY-MM-DD>]` | 严格只读查询、版本历史回溯与无状态试算本地已发布的估值研究档案（`dossier/1`，写入统一走 HTTP `PUT/DELETE`） |
| `tb event-backtest --spec <file.json> [--as-of <YYYY-MM-DD>] [--legacy-panel <dir>] [--legacy-workstation <db>] [--format json\|md] [--db <path>]` | 声明式事件流历史回测（规则 v1.1）：严格点时防前瞻、`events_eligible` 序列白名单（支持 `BAA10Y` T+1、拒收管道/重估/COT 序列）、输出 5/21/63 日收益/胜率/回撤、对照组差异、独立轮次硬门槛（`>= 4`）与过拟合告警、硬门槛结论与失效条件，与页 1 总览共用同一判定函数，绝不写库（详见 [events](events.md)） |
| `tb legacy check [--dir <path>] [--panel <path>] [--workstation <path>] [--format json\|md]` | 严格只读（SQLite `mode=ro`）核查本地可选历史数据源覆盖率、日期区间、无效行与重叠一致性，绝不写入源目录 |
| `tb warm [--base <url>] [--timeout <sec>] [--format json\|md]` | 通过本机回环 HTTP 串行预热全站 6 页与 `/api/status` 进程内缓存（供 `refresh-job.sh` 定时刷新后调用，不直接写库） |
| `tb schema {list\|--list\|<cmd>} [--format json\|md]` | 100% 离线零库查询全部 `tb` CLI 命令契约目录（`tb.schema/1` 信封）或指定命令的 Draft 2020-12 JSON Schema（支持短别名如 `market`、完整命令名如 `snapshot market` 或契约版本如 `tb.market/1`） |
| `cd backend && uv run python -m app.cli ...` | 与 `tb` 等价，不依赖脚本入口 |

- `tb` 在 `backend/pyproject.toml` 的 `[project.scripts]` 注册（`tb = "app.cli:main"`），由 uv 自带的 `uv_build` 后端以可编辑方式安装，`cd backend && uv sync` 后 `uv run tb ...` 可用。
- `--format` 默认 `json`。
- `--db` 指定数据库文件；不给时用 `TRADINGBOARD_DB` 环境变量，再不给用默认的 `data/tradingboard.sqlite`（与后端同一套 `app.db` 解析）。

## 规则与计算

### 信封与版本契约（`envelope_version = "1.0"`）

完整兼容策略、命令版本表与枚举字典见根目录 [CONTRACT_CHANGELOG.md](../../CONTRACT_CHANGELOG.md)。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `schema_version` | `str` | 按命令独立版本化的契约 ID（如 `"tb.market/1"`、`"tb.sectors/1"`、`"tb.momentum.scan/1"`）。同主版本允许增量新增字段；删改字段或枚举码升级主版本（`/2`）并保留旧字段至少 1 个主版本 |
| `envelope_version` | `str` | 统一信封容器版本，当前 `"1.0"` |
| `stability` | `str` | 契约稳定性：`"stable"`（受黄金 Schema Fixture 锁定）或 `"experimental"`（`momentum scan`、`event-backtest`，按自身 `tb schema <cmd>` 校验但允许演进） |
| `command` | `str` | `"snapshot market"` / `"snapshot breadth"` / `"snapshot sectors"` / `"snapshot volatility"` / `"snapshot holdings"` / `"momentum scan"` / `"valuation facts"` / `"valuation calc"` / `"valuation dossier list"` / `"valuation dossier get"` / `"valuation dossier history"` / `"valuation dossier validate"` / `"event-backtest"` / `"legacy check"` / `"warm"` / `"schema"` |
| `as_of` | `str \| None` | 最新完整交易日 `YYYY-MM-DD`：市场取库内 SPX 最后一根日线，广度与板块取 SPY 最后一根日线（广度支持 `--as-of` 截断），波动快照取 CBOE IV 与 SPY 最新日期，公开持仓导出取所持快照最新 `as_of`，动量榜取 SPY 截至 `--as-of`（缺省为全部）的最后一根日线；没有数据时为 `null` |
| `generated_at` | `str` | 生成时间，UTC ISO-8601，精确到秒（如 `2026-11-06T15:00:00+00:00`） |
| `data` | `object` | 命令自己的结构化内容，见下 |
| `warnings` | `list[str]` | 缺数、滞后、未连接等告警；没有时为 `[]` |

- **特例（`tb schema <cmd> --format json`）**：直接输出标准 Draft 2020-12 JSON Schema 文档（顶层为 `$schema`、`$id`、`x-schema-version`、`x-envelope-version`、`x-stability`、`x-command`、`properties`、`$defs`），不套信封以便标准 Schema 校验器直接消费；`tb schema list` / `tb schema --list` 使用标准 `tb.schema/1` 信封。

### 双字段机器可读枚举（`{code, label}`）

为消除消费端对中文展示文案的硬编码依赖，全部状态、象限、趋势、期限结构、态度、情绪、风险偏好、集中度、资金水位、拥挤度、商业模式、估值方法、档案/触发/新鲜度与门禁状态均提供统一闭集对象：

```json
{"code": "<ascii_snake_case>", "label": "<展示文案>"}
```

- **命名约定**：标量字段 `<field>` 配套 `<field>_enum`（例如 `quadrant` → `quadrant_enum`、`level` → `level_enum`、`funding_state` → `funding_state_enum`、`weekly_status` → `weekly_status_enum`；布尔门禁/覆盖/成功位使用 `gate_status_enum`、`coverage_status_enum`、`status_enum`；`Card.trend` 对象内为 `trend.trend_enum`）。
- **空值诚实语义**：可空标量字段为 `null` 时，对应 `*_enum` 严格为 `null`，绝不伪造枚举码。
- **向后兼容**：原有标量字符串字段原样保留至少 1 个主版本；新消费方一律读取 `*_enum.code`。

### `tb.market/1` 字段级实验标注（`x-stability: experimental`）

`tb.market/1` 的 JSON Schema 显式为即将重构的总览态度与历史前瞻字段标注 `"x-stability": "experimental"`：`data.environment.stance`、`data.environment.stance_enum` 以及 `data.summary.{sample_21, median_return_21, median_drawdown_21, sample_63, median_return_63, median_drawdown_63}`；客观三渠道与读数事实保持稳定契约。

### 计算来源

- 市场快照复用 `app.screens.market.market_screen`，板块快照复用 `app.screens.sectors.read_screen`（与 `GET /api/screens/sectors` 同一套计算，但不回写自建篮子日线，CLI 对库只读）。指标口径以 [market](market.md)、[sectors](sectors.md) 为准。
- 动量榜复用 `app.screens.momentum.read_momentum`（与 `GET /api/screens/momentum` 同一套计算，同样只读），口径以 [momentum](momentum.md) 为准。
- 当前时间 `now` 用 UTC，决定周线是否收完（RRG）与 `generated_at`；测试中注入固定值。
- 缺失即缺失：读数为空就输出 `null` 并写入告警，不补零、不沿用前值。
- 迷你走势（`sparkline`）与小图点列不进快照：它们只为画图，消费端需要序列时读日线。

### `snapshot market` 的 `data`

| 字段 | 内容 |
| --- | --- |
| `risk_version` | 风险状态规则版本 |
| `environment` | 只含客观字段：`conclusion`（状态名称）、`level`（`normal` / `alert` / `high` / `unknown`）、`stance`（保持保守 / 可以主动做，无结论时 `null`）、`sentiment`、`appetite`、`concentration`。**不含** `cash_floor`、`sentence`、`tiers_version` |
| `summary` | 结论（`key` / `name` / `level` / `note` / `since`）、上一交易日结论与日期、三渠道状态、规则读数的状态变化、`sample_21` / `median_return_21` / `median_drawdown_21` 与 63 日同名字段（单位 %，样本为同类结论的历史交易日数） |
| `trend_benchmarks` | `SPY` / `QQQ` 相对 200DMA 主趋势基线（`symbol` / `label` / `as_of` / `close` / `vs_ma200` / `above_ma200`，与 `snapshot breadth` 共用纯域计算） |
| `event_prompts` | 已通过 63 日硬门槛（样本 ≥ 100、独立轮次 ≥ 4、中位差 ≥ 1.5pp）并挂出的宏观事件实时判定列表（`key`、`version`、`status`、`triggered`、`prompt`、`data_as_of`、`lagging_readings` 与 63 日回测摘要） |
| `plumbing` | 确定性宏观资金/信用/杠杆管道摘要：`as_of`、`funding_state`（`ample` / `tightening` / `stressed` / `unknown`）、`sofr_iorb_bp`、`sofr_iorb_5d_median_bp`、`is_period_end_window`、`srf_takeup_bn`、`rrp_buffer_bn`、`reserves_tn`、`baa10y_pct`、`anfci`、`nfci_leverage`、`evidence_status: "descriptive_only"`、`predictive_validity: "NO-GO"` 及观测日/缺数/滞后原因 |
| `groups` | 股市、情绪、集中度、流动性、风险、利率、商品各组读数：`key`、`label`、`note`、`unit`、`value`、`as_of`、`change_mode`、`cadence`、`change_1d` / `change_1w` / `change_1m`、`state`、`state_since`、`risk_off`、`trend` |
| `sectors` | 11 个 XL 板块自身近 1 周 / 近 1 月涨跌（%） |
| `positioning` | ES / NQ 期货 COT 净头寸、历史百分位、拥挤度、日期与显式滞后说明（周二持仓/周五发布→周一可用，纯描述不参与回测） |

### `snapshot sectors` 的 `data`

| 字段 | 内容 |
| --- | --- |
| `rrg_version` | RRG 算法版本 |
| `stretch_version` | 伸展与波动分位卡口径版本（当前 `stretch-v1`） |
| `stretch_min_obs` | 自身历史分位最小有效观测天数（当前 `252`） |
| `evidence_status` | 固定 `"descriptive_only"`（纯描述性读数，非预测告警） |
| `tier_version` / `basket_version` / `resilience_version` | 核心赛道 v2 三模块版本（当前 `tier-v1` / `basket-v2` / `resilience-v1`） |
| `tier_benchmark_status` / `tier_benchmark_warning` | SPX 90% 覆盖门禁状态（`ok` / `insufficient_universe`）与静态成分幸存者偏差/覆盖不足说明 |
| `pullback_window` | 全市场统一 SPX 因果回调窗口（`active`、`phase`、`t_high`、`t_low`、`spx_drawdown_pct`、`spx_rebound_pct`、`spx_atr_pct`、`sessions_since_high`；缺 `SPX` 严禁回退 `SPY`） |
| `flows_connected` | 近 5 个交易日内是否有长桥大单快照 |
| `summary` | 进攻相对防御、动量相对低波动：`change_1w`、`above_ma50` |
| `groups` | `xl`（11）、`themes`（17）、`styles`（7）三组：`computed` 与每行 `rel_1d` … `rel_6m`、`trend`、`drawdown`、`rvol_1d` / `rvol_5d`、`large_net` / `large_net_5d`、`flow_date`、`flow_coverage`（自定义篮子 `X/N` 覆盖度与 `>=70%` 聚合门禁）、`quadrant`、`as_of`、`gap`、`stretch`，以及 `TB-S3` 增量字段：`cluster`（仅 `themes`）、`weighting_mode`（`etf` / `capped_cw` / `equal_weight_fallback`）、`median_1w/1m/3m`、`skew_gap_1w/1m`、`hype_share_1w`、`is_local_hype`、`spec_spread_1w`、`breadth_ema20_pct`、`breadth_sma50_pct`、`leader_count`、`spec_count` |
| `trails` | RRG 轨迹：周线 8 周、日线 20 日，每点 `date` / `ratio` / `momentum` |

### `momentum scan` 的参数与 `data`

| 参数 | 含义 |
| --- | --- |
| `--sector-scope` | 板块范围：`all`（全市场，默认）、`strong_xl`（仅标准 11 强板块 Top K）、`strong_themes`（仅科技/AI 强主题 Top K）、`strong_any`（强行业或强主题） |
| `--only-pullback` | 只保留满足 Stage-2 缩量回调买点且避开财报黑窗的标的；缺省输出全市场中期波段质量动量总榜并标注 `pullback_ready` |
| `--sector <代码>` | 只保留 `primary_sector` 或 `theme_tags` 命中该代码的候选（11 个 XL + 14 个非 XL 核心主题，大小写不敏感）；`coverage` 与 `warnings` 不随筛选变化 |
| `--top <N>` | 最多返回前 N 只，`0` 表示不截断（默认 `20`） |
| `--streak-top <N>` | 在榜/新进判断门槛 Top N（默认 `20`） |
| `--as-of <YYYY-MM-DD>` | 截断日：个股、`SPY` 与板块强弱都只用该日及以前的日线；缺省为最新完整交易日 |
| `--strong-xl-top-k` / `--strong-theme-top-k` | 标准 11 强板块 / 科技细分强主题各自保留的 Top K 上限（默认 `3` / `3`） |
| `--w63` / `--w126` / `--w252` | 63 日(3M) / 126 日(6M) / 252 日(12M) 质量动量三周期 Z 分权重（默认 `0.30` / `0.40` / `0.30`） |
| `--min-pullback` / `--max-pullback` | 回调买点距 20 日高点回撤下 / 上界 %（默认 `2` / `10`） |
| `--max-ema-gap` | 回调买点距 EMA10 / EMA20 最大偏离 %（默认 `3.5`） |
| `--max-rvol` | 回调买点 5 日量比上限（默认 `1.05`） |
| `--blackout-days` | 财报回避自然日数（默认 `14`） |
| `--min-rel-1m` | 回调买点 1 月相对 SPY 最小超额，百分点（默认 `0`） |
| `--min-adv` | 20 日均成交额下限，美元（默认 `20,000,000`） |
| `--min-price` | 最低收盘价，美元（默认 `10`） |
| `--min-adr20` | 近 20 日日均振幅 `ADR20%` 排名后筛选下限，`0..50`（默认 `0`，不筛选且保留 `v4` 全榜排名） |
| `--min-market-cap` | 点时市值下限，美元（例如 `10000000000` 表示 `$10B`，下界 `1,000,000`；默认关闭，严禁使用 `profile.marketCap`，缺数 Fail-Closed 剔除） |
| `--max-ann-vol` | 63 日年化实现波动率上限 %，合法区间 `(1, 500]`（默认关闭） |
| `--max-single-day-gap` | 近 126 个交易日最大单日隔夜绝对跳空上限 %，合法区间 `(0, 200]`（默认关闭） |
| `--max-atr` | 14 日 Wilder `ATR14%` 上限，合法区间 `(0, 50]`（默认关闭） |
| `--min-ttm-revenue` | 点时 SEC TTM 营收下限，美元（仅认 `filed <= as_of` 且连续 4 季 `<= 210` 天，默认关闭） |
| `--require-positive-ocf` | 要求点时 SEC TTM 经营现金流为正（仅认 `filed <= as_of` 经 YTD 拆季，默认关闭） |
| `--exclude-sectors` | 逗号分隔排除的标准 GICS 主板块代码（如 `XLU,XLRE`，默认关闭） |
| `--exclude-subindustries` | 逗号分隔排除的子行业 / SEC SIC 关键词（大小写不敏感，默认关闭；缺失元数据 Fail-Closed 剔除并告警） |
| `--per-sector-cap` | 最终 Top N 单 GICS 主板块席位上限（`>= 1`，默认不限） |
| `--delta-lookback` | 周度增量发现对比回溯交易日数，`1..60`（默认 `5`） |
| `--with-valuation-brief` | 按需为最终候选内联精简客观财务与估值摘要（单向复用 `domain/valuation.py`，默认关闭） |

`data` 为 `MomentumScreen` 去掉信封里已有的 `as_of` 与 `warnings`：`version`（`"v4"`，向后兼容）、`screener_version`（`"v5"`）、`sector_scope`、`only_pullback`、`sector`、`params`（本次生效的全部 v4/v5 权重与阈值）、`strong_xl`、`strong_themes`、`featured_picks`、`sector_options`、`coverage`（含 `universe_count`、`evaluated_count`、`excluded_by_*`、`survivorship_bias_disclosed`）、`earnings_coverage`、`weekly_delta`（`new_weekly_entrants`、`sustained_leaders`、`pullback_ready`、`dropped_from_top`）与 `candidates`（含 `r2_126d`、`downside_vol`、`ma200`、`z_63d / z_126d / z_252d`、`adr20_pct`、`atr14_pct`、`ann_vol_63d`、`max_single_day_gap_126d`、`market_cap`、`mcap_source`、`ttm_revenue`、`ttm_ocf`、`subindustry`、`final_rank`、`weekly_status`、`prior_rank`、`valuation_brief`），字段含义见 [momentum](momentum.md)「接口与表」。

### 告警

| 命令 | 条件 | 告警 |
| --- | --- | --- |
| 两者 | 基准没有日线（`as_of` 为空） | 写明缺哪只基准、哪些结论无法计算 |
| market | 风险结论为 `unknown` | 风险结论数据不足 |
| market | 读数 / XL 板块条 / 期货持仓的值为空 | 合并为一条，列出全部缺项名称 |
| market | 读数日期落后 `as_of` 超过 4 个自然日（周度读数 14 天） | 合并为一条，列出名称与各自截止日 |
| sectors | 长桥资金流未连接 | 大单净额为空，不代表净额为 0 |
| sectors | 行 `gap` 不为空 | 按缺口原因合并，列出代码 |
| sectors | 行日期落后 `as_of` 超过 4 个自然日 | 合并为一条，列出代码与各自截止日 |
| momentum | 无 `SPY` 日线、财报日历为空或覆盖不足、有未归类标的、无强板块、`--as-of` 早于最新交易日（幸存者偏差） | 与 `GET /api/screens/momentum` 的 `warnings` 相同，见 [momentum](momentum.md) |

`shortcut: 滞后按自然日阈值判断（覆盖长周末与 FRED 晚一天），不按交易日历；有交易日历后改为按缺失交易日数。`

### Markdown（`--format md`）

标题写命令与 `as_of`，其下生成时间；正文是关键字段的表格（缺失显示"—"）；最后一节列出全部告警，没有时写"无"。Markdown 不含现金下限文案。动量榜 Markdown 依次写规则版本（`v4` / `screener v5`）/ 模式 / 板块范围 / 权重 / 财报覆盖区间、覆盖与 v5 分桶剔除计数、标准 11 强板块表、科技/AI 强主题表、动量榜表（强板块/强主题标签加粗）、`## 周度增量变化`（新进 / 持续领涨 / 跌出前 N）以及启用 `--with-valuation-brief` 时的 `## 客观估值摘要（按需内联）`，无符合条件标的时写"无符合条件的标的"。

### 退出码与错误

| 情况 | 退出码 | 输出 |
| --- | --- | --- |
| 成功（有告警也算成功） | 0 | stdout：JSON 或 Markdown |
| 参数错误（未知命令、`--format` 取值非法、`--as-of` 不是 `YYYY-MM-DD`、阈值不是数字） | 2 | stderr：用法与错误 |
| 阈值组合非法（如回撤上下界颠倒、量比上限 ≤ 0）或 `--sector` 不是已知代码 | 1 | stderr：`tb: error: 参数无效：...` |
| 数据库文件不存在、不是 SQLite 或无法打开 | 1 | stderr：`tb: error: ...`，不创建新库 |

## 数据

不新增表。只读 `daily_bars`、`series_points`、`flow_snapshots`、`cot_snapshots`，动量榜另读 `etf_holdings`、`earnings_calendar`，并在启用 v5 市值/基本面/子行业或 `--with-valuation-brief` 时按需只读 `financial_facts`、`edgar_submissions`、`fundamentals`、`valuation_snapshots`、`estimate_snapshots`（经 `app.data.store`）。打开数据库沿用 `app.db.connect`（与后端一致）；不写任何行。

## 接口与表

| 代码 | 作用 |
| --- | --- |
| `app/cli/__init__.py` | `main(argv=None, now=None) -> int`：解析参数、打开数据库、分发命令（含离线 `schema` 子命令） |
| `app/cli/__main__.py` | `python -m app.cli` |
| `app/cli/contracts.py` | 集中命令契约注册表（`schema_version`/`stability`/别名）、兼容策略与双字段 `{code, label}` 枚举增强器 |
| `app/cli/schemas.py` | 离线 Draft 2020-12 JSON Schema 生成器、`tb schema list` 目录数据与 Markdown 渲染 |
| `app/cli/envelope.py` | 信封组装（自动绑定契约版本与枚举增强）、JSON 输出与告警辅助 |
| `app/cli/snapshots.py` | `snapshot market` / `breadth` / `sectors` / `volatility` / `holdings` 的 `data`、告警与 Markdown |
| `app/cli/momentum.py` | `momentum scan` 的参数、`data` 与 Markdown |
| `app/cli/valuation.py` | `valuation facts` / `valuation calc` 的参数、`data` 与 Markdown |
| `app/cli/dossier.py` | `valuation dossier {list\|get\|history\|validate}` 的只读参数、`data` 与 Markdown（写入统一走 HTTP） |
| `app/cli/events.py` | `event-backtest` 与 `legacy check` 的参数、只读执行、`data` 与 Markdown |

CLI 自身不新增 HTTP 路由；动量榜的 `GET /api/screens/momentum` 属于 [momentum](momentum.md) 模块。

## 完成标准

- `uv run tb snapshot market --help` 与 `uv run python -m app.cli snapshot market --help` 都可用。
- 空库：两条命令都输出合法信封，`as_of` 为 `null`，`warnings` 写明缺数，退出码 0。
- 有数据：信封字段齐全，`as_of` 为基准最后交易日；市场 `environment` 不含 `cash_floor`，JSON 与 Markdown 都不出现"现金不低于"。
- 板块快照有三组共 31 行与轨迹；运行后库内不新增自建篮子日线。
- 数据库不存在或不可读、参数非法时退出码非 0，stderr 有明确错误。
- `tb momentum scan` 空库输出合法信封（`as_of` 为 `null`、告警写明缺 SPY），有数据时候选与 `GET /api/screens/momentum` 一致；运行前后数据库内容逐行一致。
- `tb schema list` 与 `tb schema market` 在无数据库文件时离线成功（退出码 0，不创建库）；全部 `stable` 命令的 JSON Schema 与 `backend/tests/fixtures/cli_contracts/*.schema.json` 逐字节一致，全部 16 条命令的真实 JSON 输出均通过自身 Schema 校验。
- 测试只用临时数据库，不联网、不读本机正式库。

## 待定

- 滞后阈值改为按交易日历计算。
