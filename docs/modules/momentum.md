# 动量榜扫描器（v2.3 · 规则 v4 中期波段质量动量 + 机构级 Screener v5 与周度增量发现）

## 用户结果

开盘前基于上一完整交易日收盘数据，对标普 500 与自定义科技/AI 细分篮子按 **中期波段质量动量 v4（63日 30% / 126日 40% / 252日 30%：对数价格 OLS 回归斜率 × 趋势平滑度 $R^2$ ÷ $\sqrt{\text{下行波动率}}$，经 1%/99% 缩尾与二次横截面标准化，统一满 253 交易日准入）** 排出客观动量榜（默认聚焦 **Top 20**），按官方静态 **GICS 标准 11 行业（`XL*`）** 完整归类（取非下降趋势 Top 3 强板块），并透明展示 **1 日 / 5 日排名变化**、**Top 20 连续在榜天数 / 20 日在榜率 / `新进` 标记**、**行业内排名**、**趋势平滑度 `R²` 与下行波动率**、**Stage-2 趋势状态（多头 / 震荡 / 破位）**，再从前 10 名中按确定性规则客观标出最多 **2 只具备缩量回调买点的精选标的**。在此基础上，**机构级 Screener v5（`screener_version: "v5"`）** 以严格无偏、排名后（post-scoring）且全部默认关闭的参数体系，支持点时市值、63 日年化波动率、126 日最大单日隔夜跳空、14 日 ATR%、点时 SEC TTM 营收与正经营现金流、参数化板块/子行业排除、单 GICS 主板块席位上限、与 N 交易日前同参数对比的 **周度增量发现（`weekly_delta`）** 以及按需内联的 **客观财务与估值摘要（`valuation_brief`）**。所有阈值、排除项与权重完全参数化，不含任何个人持仓、主观行业偏见或期权仓位硬编码。

## 页面

- **网页看板第 5 页（`/momentum`）**：纳入分组胶囊顶栏（`选股` 分组，快捷键 `5`）。
  - **两层渐进披露（默认 9 列精简 + 17 列专家切换 `?view=expert`）**：
    - 顶栏合并为单条吸顶工具栏：顶部提供三档一键无状态筛选预设切换——**「稳健质量动量（v4 默认）」**（`sector_scope=all`、`min_avg_dollar_volume=20_000_000`、`min_adr20_pct=0`）、**「高弹性波段（流动性 + ADR + 强势板块）」**（`sector_scope=strong_any`、`min_avg_dollar_volume=50_000_000`、`min_adr20_pct=3.5`）与 **「机构卫生（防跳空 + 控波动 + 板块上限）」**（`min_avg_dollar_volume=50_000_000`、`max_ann_vol=65`、`max_single_day_gap_pct=15`、`max_atr_pct=6`、`per_sector_cap=4`），并附轻量无状态 **本周视角**（`全榜` / `本周新进` / `持续领涨`，URL `?weekly=...`）；所有预设与视角仅由 URL 参数驱动、**绝不写入 `localStorage` 持久化个人偏好**（调整 20 日均额下限时重算底池横截面排名并显式标注；前端温热缓存版本号随契约升级同步递增至 `WARM_CACHE_SCHEMA = 4`）；其下为行业范围（`全部行业` / `仅强行业` / `强行业/主题`）、趋势过滤、标准 11 行业下拉、精选/买点/新进快捷筛选、搜索框、精简/专家切换、`ⓘ 口径` 与强板块芯片栏；
    - **第 1 层（默认精简 9 列）**：`# / Δ5d`、趋势色点 + 代码 + 在榜徽标、标准行业与行业内排名、质量分 + 分位进度条 + 前 X%、`63/126/252` 三色 Z 热度块（悬停见精确 Z 值与 R²）、**`ADR20%`**、**`ATR14%`**、回调% + `缩量` 标记、合并信号（优先级：`★ 精选` > `买点` > `财报黑窗 ⚠` > `财报未知` > `—`）；
    - **第 2 层（停靠/覆盖检视面板）**：≥1440px 精简视图下右侧 40% 停靠（<1440px 或专家视图为覆盖抽屉），顶部提供纯事实结论条，按决策顺序呈现：① 为什么在榜（质量分/Z/R²/下行波动/RS）② 趋势健康（EMA20/EMA50/MA200 阶梯）③ 回调条件（7 项 ✓/✗ 检查表）④ 持续性、周度增量状态（`weekly_status` / `prior_rank`）与行业排名 ⑤ 风险窗口、波动与机构卫生指标（`ADR20%` / `ATR14%` / `ann_vol_63d` / `max_single_day_gap_126d` / `market_cap` / `ttm_revenue` / `ttm_ocf`）与流动性，以及按需内联的客观估值摘要（`valuation_brief`）；
    - **专家视图（17 列，分组表头 `排名 | 标的 | 动量质量 | 波动弹性 | 回调与流动性 | 事件`）**：完整保留全量 17 列字段与排序，同步写入 `?view=expert` 并记住视图偏好。
- **标准 CLI**：`tb momentum scan` 输出带标准信封（`schema_version`、`as_of`、`generated_at`、`data`、`warnings`）的 JSON 或 Markdown（`--format md`）。

## 规则与计算

核心纯计算位于 `backend/app/domain/momentum.py`（动量 v4 评分核心 `MOMENTUM_VERSION = "v4"`）、`backend/app/domain/screener.py`（机构级 Screener v5 过滤、点时财务解析、周度增量与按需估值摘要 `SCREENER_VERSION = "v5"`）与 `backend/app/domain/momentum_tags.py`（板块分层与双标签归类），严格零 I/O、零未来函数、纯 Python（不引入 pandas/numpy）。改动默认权重、公式或规则时必须升级对应版本并同步更新基准测试与下游契约测试。

调用方须保证入库日线均为已完成交易日（`daily_bars` 在刷新时由 `bars.is_session_complete` 过滤），并在同一次扫描中对 `sector_strengths` 与 `as_of` 使用同一截止口径；若输入包含重复日期，`domain/momentum.py` 显式抛出 `ValueError` 拒绝静默污染。

**底池行情对齐护栏（`MIN_ALIGNMENT_COVERAGE = 80%`、`ALIGNMENT_LOOKBACK_DAYS = 10`）**：
- 当未指定 `--as-of`（默认查看最新完整交易日）且最新 `SPY` 交易日底池有效对齐率 `< 80%`（例如仅跑完轻量 `make refresh` 尚未补齐 SPX 500 成分股）时，`resolve_aligned_as_of` 自动向前最多回溯 10 个 `SPY` 交易日，取最近达到 `≥ 80%` 对齐的交易日作为统一截断日（同步对齐强板块与动量排名，无跨日前瞻），并在 `warnings` 与页面顶部黄色告警条显式提示运行 `make refresh-spx SOURCE=longbridge`；
- 若显式传入 `--as-of YYYY-MM-DD`，严格尊重用户指定截断日，绝不静默改日期；当对齐率 `< 80%`（或近 10 日均未达 80%）时，保留当前截断日并在 `warnings` 如实告警覆盖不完整。

### 1. 标准 11 板块与科技细分主题独立强弱排名（高区分度）

`XL`（11 大标准行业）与 `THEMES`（13 个科技/AI 细分主题）**各自独立评选强板块，互不混排**：
- **入围条件**：`rel_1m >= strong_sector_min_rel_1m`（默认 `0.0` pp），**趋势不为 `下降`**（`trend != "下降"`），且周线 RRG 象限为 `领先` 或 `改善`（若周线历史不足导致 `quadrant is None`，降级要求 `trend == "上升"`）；
- **Top-K 截断**：在各自组内按 `(-rel_1m, -rel_3m, symbol)` 降序排序，分别只取前 `strong_xl_top_k`（默认 **`3`**）名作为 `strong_xl`、前 `strong_theme_top_k`（默认 **`3`**）名作为 `strong_themes`。

### 2. 标的池与双标签自动归类

- **扫描底池**：标普 500 成分股（`backend/app/data/spx_members.json`）+ `universe.py` 中 4 个自定义科技篮子（`MEM`、`OPTX`、`SERV`、`AIDC`）的非标普成分股（`build_universe` 去重保序）。
- **主行业标签（`primary_sector`）**：优先读取静态官方 GICS 11 行业映射表（`backend/app/data/spx_sectors.json`，覆盖全部 500 只标普成分股与 10 只自建篮子非标普成分股，支持 `BRK.B`/`BRK-B` 标准化），缺省时回退 `etf_holdings` 中权重最高的标准 11 行业 `XL*` ETF；仍无映射的记为 `None`（不编造分类，`untagged_count` 显式披露）。
- **主题标签（`theme_tags`）**：在底层数据结构中独立保留命中的 `THEMES` ETF 持仓与 `BASKET_MEMBERS` 篮子，**不与标准 11 行业混排**。
- **独立强归属标记**：`in_strong_xl`（主行业命中 `strong_xl`）、`in_strong_theme`（任一主题命中 `strong_themes`）、`in_strong_sector = in_strong_xl or in_strong_theme`。

### 3. 中期波段质量动量 v4（核心排名公式）

对每只标的按截断日 `as_of` 丢弃之后全部数据（点时防前瞻）；统一要求基本可交易与完整历史门槛：
- `len(usable) >= min_bars`（默认 **`253`** 个交易日，满足 252 个对数日收益与 MA200 / EMA50 斜率计算，消除次新股单周期归一化方差膨胀）、最新日线对齐 `as_of`、收盘价 `>= min_price`（默认 `$10`）、近 20 日均成交额完整非空且 `>= min_avg_dollar_volume`（默认 `$20,000,000`）。

对所有通过准入门槛的标的，计算三个中期波段周期（**63 日 / 126 日 / 252 日**）的**下行风险约束质量动量因子**：
1. **统一年化下行波动率 $\sigma_{\text{down,u}}$（Sortino 口径，仅惩罚下跌不惩罚向上放量突破）**：
   $$\sigma_{\text{down}}(M) = \sqrt{\frac{1}{M}\sum_{j=t-M+1}^{t}\min(0,\; \ln(C_j/C_{j-1}))^2} \times \sqrt{252}$$
   取 126 日与 252 日较大值并设下限 `VOL_FLOOR = 12%`（防止收购套利/极低波标的除零放大）：$\sigma_{\text{down,u}} = \max(\sigma_{\text{down}}(126),\; \sigma_{\text{down}}(252),\; 0.12)$。
2. **分周期对数价格 OLS 回归斜率与路径平滑度 $R^2$**（$W \in \{63, 126, 252\}$）：
   对窗口内 $y_k = \ln(C_{t-W+1+k})$ 对时间 $k = 0 \dots W-1$ 做最小二乘拟合，得年化连续对数斜率 $\beta_{\text{ann},W} = \text{slope}_W \times 252$ 与拟合优度 $R^2_W \in [0, 1]$（过滤单日跳空锯齿伪动量；平盘零方差标的排除）。
3. **单周期原始质量因子**：
   $$Q_{W,i} = \frac{\beta_{\text{ann},W,i} \cdot R^2_{W,i}}{\sqrt{\sigma_{\text{down,u},i}}}$$
4. **原始层 1%/99% 对称缩尾 + 横截面标准化 + 二次再标准化**：
   - 各周期在原始 $Q_{W,i}$ 层先做对称 **1% / 99% Winsorize**（防止 1–2 只极端异动股扭曲全池均值与标准差），再算样本 Z-Score 并截断至 `[-3.0, +3.0]` 得 $Z_{63,i}, Z_{126,i}, Z_{252,i}$；
   - 按中期波段默认权重 **`w_63 = 0.30`、`w_126 = 0.40`、`w_252 = 0.30`** 加权合成后，在全底池横截面上做**二次标准化**（消除相关性导致的尾部压缩）并截断至 `[-3.0, +3.0]` 得 $Z_{\text{comp},i}$；
   - **正映射最终质量分**：
     $$\text{score}_i = \begin{cases} 1 + Z_{\text{comp},i} & Z_{\text{comp},i} \ge 0 \\ \frac{1}{1 - Z_{\text{comp},i}} & Z_{\text{comp},i} < 0 \end{cases}$$
     （值域 `[0.25, 4.00]`，中枢 `1.00`，同步输出全底池百分位 `momentum_rank_pct` `0.0–100.0`。）
- **排序**：严格按 `(-score, -z_composite, symbol)` 降序排名，**不受板块加分或趋势硬筛干扰**。

### 4. Stage-2 趋势状态、独立回调买点（`pullback_ready`）与财报黑窗

- **Stage-2 趋势状态（`trend_state`）**：
  - **`多头`（Stage-2 主升）**：同时满足 `close > ema20 > ema50`、**`close > ma200`** 且 **`ema50 >= ema50_{t-20}`**（50 日指数均线近 20 交易日走平或向上，排除熊市反弹与均线下行反弹）；
  - **`震荡`**：不满足严格 Stage-2 多头，但仍 `close > ema50`（保留趋势中的健康回踩与修复过渡）；
  - **`破位`**：`close <= ema50`。
- **独立回调买点（`pullback_ready`）**：全部满足以下客观条件记 `True`，否则列明 `pullback_reasons`：
  1. `trend_state == "多头"`（Stage-2 均线多头）且 1 月相对 `SPY` 对齐超额 `rel_1m >= min_rel_1m`（默认 `0.0` pp）；
  2. 距近 `high_window`（默认 `20`）日最高价回撤 `pullback_pct` 落入 `[-10.0%, -2.0%]`；距 `EMA10/20` 最近偏离 `ema_gap_pct <= 3.5%`；5 日相对量比 `rvol_5d <= 1.05`（缺失不补零）；
  3. **财报黑窗与覆盖边界**：黑窗 `[as_of, as_of + 14d]` 内有财报标 `"blackout"`（且 `pullback_ready = False`）；覆盖区间不足标 `"unknown"` 并在 `warnings` 明确告警；仅完整覆盖且无财报时标 `"clear"`。

### 5. 排名变化、持续在榜与前 10 精选买点（严格点时无前瞻）

- **行业内排名（`sector_rank` / `sector_total`）**：在全底池已评分标的内部按相同 `primary_sector` 排序给出行业第几名。
- **点时排名变化与持续在榜**：仅使用 `<= as_of` 的近 `streak_window`（默认 `20`）个完整交易日，逐日按同一 `v4` 公式用 $O(1)$ 前缀和回算全底池横截面排名（与逐日调用 `scan(as_of=d)` 逐位一致），输出 `rank_change_1d`、`rank_change_5d`、`streak_days`、`days_in_top_20d`、`is_new_entry`。
- **前 10 精选买点（`featured_picks`）**：严格从总榜前 10 且满足 `pullback_ready == True` 的标的中，按 `(not in_strong_xl, -score, symbol)` 客观标出最多 2 只并附事实依据（含平滑度 `R²`）；不足 2 只绝不硬凑。

### 6. 波段波动弹性指标（`adr20_pct` / `atr14_pct`）与 `min_adr20_pct` 排名后筛选

在严格截断至 `<= as_of` 的已完成日线上纯函数计算，**100% 拆股不变且严格点时防前瞻**，不改变 `v4` 核心质量分公式：
- **`adr20_pct`（近 20 日日均振幅 %）**：采用美股波段通用口径 `100 × (mean(high / low) - 1)`（取最后 20 根日线）；不足 20 根或窗口内任一根 bar 存在非有限值、`low <= 0` 或 `high < low` 时返回 `None`（不跳过坏 bar、不补零）；
- **`atr14_pct`（14 日 Wilder ATR %）**：`Wilder_ATR(14) ÷ close_t × 100`，其中真实波幅 $\text{TR}_i = \max(H_i - L_i,\; |H_i - C_{i-1}|,\; |L_i - C_{i-1}|)$。不足 15 根返回 `None`；当历史充足时固定截取最后 `141` 根日线（14 日 SMA 种子 + 126 步 Wilder 平滑，初值残留权重 $< 10^{-4}$），确保 253 根与 300 根历史产出逐位一致且不受 141 日之前异常 bar 污染；窗口内任一 bar 存在非有限 `H/L/C`、`low <= 0`、`close <= 0` 或 `high < low` 时返回 `None`；
- **`min_adr20_pct` 排名后筛选（范围 `0.0 <= min_adr20_pct <= 50.0`，默认 `0.0`）**：在全池 `v4` 质量分、总榜排名、行业内排名、连续在榜与精选买点计算完成后执行（与 `sector_scope` / `only_pullback` 同层，位于 `top_n` 截断之前）。默认 `0.0` 时完全不过滤（包含 `adr20_pct is None` 标的），保证现有 `v4` 排名逐位不变；当 `min_adr20_pct > 0` 时仅保留 `adr20_pct is not None and adr20_pct >= min_adr20_pct` 的标的，且保留其原有全池 `rank` 与 `score`。

### 7. 机构级 Screener v5 排名后卫生过滤、Fail-Closed 覆盖统计与周度增量发现

所有 Screener v5 参数全部默认关闭（`None` / `False` / `()`），在默认状态下 **不触发任何额外财务查库、不改变全池 `v4` 横截面 Z 分与排名，与现有 `v4` 排名逐位一致**；任何 v5 过滤均作用于 `v4` 全池评分与排名之后（post-scoring），严禁污染基础动量因子横截面：

1. **波动、跳空与 ATR 上限（100% 拆股不变、严格点时截断至 `<= as_of`）**：
   - **`ann_vol_63d`（63 日年化实现波动率 %）**：对最近 63 个对数日收益 $\ln(C_t / C_{t-1})$ 计算样本标准差（`ddof=1`）并乘以 $\sqrt{252} \times 100$；不足 64 根有效日线或窗口内含非正/非有限收盘价时返回 `None`。阈值 `max_ann_vol` 单位为百分比（合法区间 `(1.0, 500.0]`，拒收 `<= 1.0` 防止小数/百分比混淆）。
   - **`max_single_day_gap_126d`（近 126 交易日最大单日隔夜跳空 %）**：$\max_{t} |O_t / C_{t-1} - 1| \times 100$（需至少 127 根有效日线，窗口内任一 `open_t` 或 `close_{t-1}` 非有限或 `<= 0` 返回 `None`）。阈值 `max_single_day_gap_pct` 单位为百分比（合法区间 `(0.0, 200.0]`）。
   - **`max_atr_pct`**：直接复用 Wave 2D-1 的 `atr14_pct`（合法区间 `(0.0, 50.0]`）。
2. **严格点时市值（`min_market_cap`）与 SEC 基本面门禁（`min_ttm_revenue` / `require_positive_ocf`）**：
   - **三层点时市值链路（严禁使用无日期的 `fundamentals.profile.marketCap` 参与门禁）**：
     - Tier 1（`sec_facts`）：仅用 `filed <= target_date` 且距期满 `<= 210` 天的 SEC 覆盖页股本 `EntityCommonStockSharesOutstanding` 或最新季报稀释股本，经 `domain/share_basis.py` 拆股口径对齐后乘以 `close(target_date)`（存在拆股口径冲突或未解释阶跃截断时保守置 `None`）；
     - Tier 2（`fmp_quarter`）：回退历史 `fundamentals.income_quarter` 中 `acceptedDate / filingDate <= target_date` 且 `<= 210` 天前的 `weightedAverageShsOutDil × close(target_date)`（FMP 已自带拆股调整，不重复乘 `share_basis`）；
     - Tier 3（`valuation_snapshot`）：回退 `valuation_snapshots` 中 `created_at[:10] <= target_date` 且 `<= 210` 天的隐含股本 `snap_mcap / close(snap_day) × close(target_date)`。
   - **点时 SEC TTM 营收与经营现金流**：**仅信任 `filed <= target_date` 的 SEC `financial_facts`**，经 `domain/edgar_facts.facts_to_valuation_fundamentals` 完成现金流 YTD 拆季（`Q2 = 6M - Q1`、`Q3 = 9M - 6M`、`Q4 = FY - 9M`），并严格要求连续 4 季完整且最新期满距 `target_date <= 210` 天；任何晚于 `as_of` 申报的财报绝不泄露。
3. **无偏板块/子行业排除与单板块席位上限**：
   - **`exclude_sectors`**：按标准 GICS `XL*` 代码排除（不预置任何行业偏见）；
   - **`exclude_subindustries`**：对 `fundamentals.profile.industry` 与 `edgar_submissions.sic_description` 做大小写不敏感子串匹配；启用该过滤时，双源均缺失子行业元数据的标的一律 **Fail-Closed 剔除** 并在 `warnings` 明确披露缺失数量；
   - **`per_sector_cap`**：对通过全部卫生过滤的有序候选池按主行业 `primary_sector` 施加单板块最多保留 $K$ 个席位的上限（释放后续强板块候选晋级，并赋予连续 `final_rank`；当任一 v5 过滤启用时，`featured_picks` 严格从过滤后存活池中重新评选，绝不推荐被卫生规则剔除的标的）。
4. **Fail-Closed 单桶互斥计数与缺失覆盖告警**：
   - 任一 v5 过滤启用时，缺失对应点时数据的标的一律保守剔除并归入 `excluded_by_missing_data`（绝不补零或放行）。
   - `coverage` 披露 `universe_count`、`evaluated_count`、`excluded_by_market_cap`、`excluded_by_vol_or_gap`、`excluded_by_fundamental`、`excluded_by_missing_data`、`excluded_by_sector_or_subindustry`、`excluded_by_sector_cap` 与 `survivorship_bias_disclosed: true`，并在已入围动量评分池（`len(core.all_ranked)`，即剔除未满足 253 日历史或低价/低流动性/零波动前筛后的有效评分池）上满足精确单桶互斥恒等式：
     `len(core.all_ranked) == len(survivors) + excluded_by_v4_filter + excluded_by_sector_or_subindustry + excluded_by_missing_data + excluded_by_market_cap + excluded_by_vol_or_gap + excluded_by_fundamental + excluded_by_sector_cap`。
   - 当任一已启用维度在已评估非排除池中的点时数据缺失比例超过 **10%** 时，在 `warnings` 明确告警缺失率与维度分布。
5. **周度增量发现（`weekly_delta`，默认 `delta_lookback_sessions = 5`，范围 `1..60`）**：
   - 将当前截断日 `as_of` 的有效 Top 榜（`effective_top = top_n if top_n > 0 else streak_top_n`）与 `delta_lookback_sessions` 个 `SPY` 交易日前（`prior_as_of`）**完全相同参数与严格点时截断（`<= prior_as_of`）** 的历史扫描结果对比：
     - 零排名后过滤时走 $O(1)$ 历史排名快路径；启用任一过滤时复用 $O(1)$ `v4` 历史排名并对 `prior_as_of` 点时切片回放同一套过滤与 `per_sector_cap`（若 `sector_scope != "all"` 则同步使用 `prior_as_of` 点时强板块标签）。
   - 输出 `new_weekly_entrants`（本周新进）、`sustained_leaders`（持续领涨）、`pullback_ready`（当前榜内回调买点）与 `dropped_from_top`（跌出前 N，附带确定性退出原因 `drop_reason`），并在每只入选候选上标注 `weekly_status`（`"new_entrant"` / `"sustained_leader"`）与 `prior_rank`。
6. **按需客观财务与估值摘要（`with_valuation_brief = False`）**：
   - 默认关闭零开销；启用时仅对最终返回候选按需加载 5 年日线（`HISTORY_DAYS = 1260`，严格截断 `<= as_of`）与一致预期快照，单向复用 `domain/valuation.analyze_symbol` 组装只读摘要（商业模式、点时市值与来源——若点时三层均缺而回退至估值模块展示市值则显式标注 `mcap_source: "valuation_fallback"`，严禁用于门禁、TTM 营收/增速/毛利率/OCF/FCF 收益率、TTM/Forward PE、与估值工作台逐位一致的 5Y 分位 `pe_5y_pct`、PB/PS/EV-Sales/EV-EBITDA 及财务质检告警标记），**绝不影响排名、过滤或新增外部网络爬取**。

## 数据

完全复用现有 SQLite 表，不新增外部数据源或数据库表：
- `daily_bars`（批量加载近 **300** 根日线，完整覆盖 20 日在榜回溯 + 253 根完整历史与 MA200 / EMA50 斜率）；
- `etf_holdings`、`earnings_calendar`、`backend/app/data/spx_members.json`、`backend/app/data/spx_sectors.json` 与 `backend/app/universe.py`；
- 按需批量只读加载（默认 `v4` 调用零额外 SQL，启用市值/基本面/子行业过滤或 `with_valuation_brief` 时按 90 标的/批分块查询）：`financial_facts`、`edgar_submissions`、`fundamentals`、`valuation_snapshots`、`estimate_snapshots`。

## 接口与表

- 不新增数据库表（只读现算）。
- `GET /api/screens/momentum`（`operation_id = getMomentumScreen`）：
  - 查询参数（均可选）：既有 v4 参数（`sector_scope`、`only_pullback`、`sector`、`top_n`、`streak_top_n`、`streak_window`、`pick_top_pool`、`pick_count`、`strong_xl_top_k`、`strong_theme_top_k`、`w_63`、`w_126`、`w_252`、`min_pullback_pct`、`max_pullback_pct`、`max_ema_gap_pct`、`max_pullback_rvol`、`earnings_blackout_days`、`min_rel_1m`、`min_avg_dollar_volume`、`min_price`、`min_adr20_pct`）以及新增 v5 参数（`min_market_cap`、`max_ann_vol`、`max_single_day_gap_pct`、`max_atr_pct`、`min_ttm_revenue`、`require_positive_ocf`、`exclude_sectors`、`exclude_subindustries`、`per_sector_cap`、`delta_lookback_sessions`、`with_valuation_brief`）。
  - 返回 `MomentumScreen`：保持 `version`（`"v4"`）100% 向后兼容，并增量返回 `screener_version`（`"v5"`）、`weekly_delta`、`params`（含全部 v5 字段）、`coverage`（含 `universe_count`、`evaluated_count`、`excluded_by_*`、`survivorship_bias_disclosed`）与 `candidates`（增量含 `ann_vol_63d`、`max_single_day_gap_126d`、`market_cap`、`mcap_source`、`ttm_revenue`、`ttm_ocf`、`subindustry`、`final_rank`、`weekly_status`、`prior_rank`、`valuation_brief`）。
- CLI：`tb momentum scan` 支持全部 v4 与 v5 flags（见 [cli](cli.md)）。

## 完成标准

- 固定合成底池上，`log_slope_r2`、`downside_volatility`、`swing_quality_factor`、1%/99% 缩尾、二次标准化与得分映射与手算标准答案精确一致；$O(1)$ 前缀和与直接计算逐位一致；
- 验证极端异常值经 1%/99% 缩尾不压扁其余标的、平滑趋势严格战胜单日跳空锯齿、下行波动非对称性（低回撤胜过宽幅下杀）、Stage-2 三态边界（低于 MA200 或 EMA50 向下均判 `震荡` 而非 `多头`）、不足 253 日次新股不进入主榜；
- 验证点时截断防前瞻（个股与 SPY 在 `as_of` 后追加未来极端行情，`adr20_pct`/`atr14_pct`/`ann_vol_63d`/`max_single_day_gap_126d` 与排名结果逐位一致；晚于 `as_of` 申报的 SEC `financial_facts` 绝不泄露；无日期 `profile.marketCap` 严禁用于市值门禁）；
- 验证 `adr20_pct` / `atr14_pct` / `ann_vol_63d` / `max_single_day_gap_126d` 拆股不变、默认全部 v5 参数关闭时与 `v4` 排名逐位一致、`+28%` 单日跳空被 `--max-single-day-gap 15` 拦截、`per_sector_cap=3` 释放名额且 `featured_picks` 严禁选入被截断标的、Fail-Closed 计数恒等式与 `>10%` 缺失告警准确、`weekly_delta` 四类归属与快慢路径一致，以及 `with_valuation_brief` 单向隔离不改变候选排序；
- `make check` 全绿、`make verify-smoke` 与独立异构盲审通过。

## 待定与已知限制

- **静态 GICS 与成分快照**：`spx_members.json` 与 `spx_sectors.json` 为当前静态快照，历史 `--as-of` 回放存在幸存者偏差（`coverage.survivorship_bias_disclosed = true`，历史模式自动追加告警）。
- **子行业元数据**：FMP `profile.industry` 与 SEC `edgar_submissions.sic_description` 均为最新静态归类而非逐日历史标签，且缺失时在启用 `exclude_subindustries` 下采取 Fail-Closed 剔除并显式告警。
- **失效条件**：剧烈动量崩盘（熊市急速反转、系统性流动性危机）期间，中长线动量因子可能出现显著回撤，需结合页 1 总览 Regime 灯号与页 3 波动/信用状态协同判断。
