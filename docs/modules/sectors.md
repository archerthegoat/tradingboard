# 板块轮动

## 用户结果

用于机会发掘：找资金正在转向的板块并从中挑候选标的；对比进攻和防御板块，判断风险偏好；给名单里的标的提供所属板块的背景。

"轮动"用价格相对强弱、成交量和大单流向表示，不等于真实资金流。真实的 ETF 净申赎数据需要付费，放到之后的候选里。

## 板块范围

用 ETF 代表板块，不自己维护成员名单。

| 分组 | ETF / 篮子 |
| --- | --- |
| 标准 11 板块 | XLK 科技、XLC 通信、XLY 可选消费、XLP 必选消费、XLE 能源、XLF 金融、XLV 医疗、XLI 工业、XLB 材料、XLU 公用事业、XLRE 地产 |
| 核心赛道（17 行，4 大集群） | **AI底座**：`SMH` 半导体、`MEM` DRAM（`MU/SKHY/SNDK/WDC/STX`）、`OPTX` 光通信（`COHR/LITE/CIEN/GLW/FN/MRVL/CRDO/ALAB/APH`）、`SERV` 服务器与液冷（纯硬件：`DELL/SMCI/HPE/VRT/NVT/MOD`）、`AIPOWER` AI 电力与核电（`CEG/VST/NRG/TLN/ETN/GEV/BE/OKLO`）、`AIDC` NeoCloud（`ORCL/CRWV/NBIS/IREN/APLD/CIFR`）；**软件前沿**：`IGV` 软件、`CYBERSEC` 网络安全（10 只纯 US-GAAP 网安股）、`QUANTUM` 量子计算（`IONQ/QBTS/RGTI/QUBT/ARQQ`）、`ORBITAL` 商业航天与卫星（`RKLB/ASTS/LUNR/PL/IRDM/GSAT/SATS/RDW`）；**消费防御**：`RETAIL` 核心消费零售（`AMZN/WMT/COST/HD/LOW/TGT/TJX/DG`，附 `AMZN` 云业务纯度说明）、`XLP` 必选消费、`XLV` 医疗、`XLU` 公用事业；**周期国防**：`XBI` 生物科技、`ITA` 航空国防、`KRE` 区域银行。新增自定义篮子统一采用 6+ 字符非冲突代码（绝不与真实美股/ETF 代码重名）；退役旧主题 ETF（`SKYY/CIBR/DTCR/GRID`）保留在 `TRACKED` 与事件目录中以确保历史回测兼容；动量榜 `strong_themes` 通过 `MOMENTUM_THEMES`（14 项）严格排除 `XLP/XLV/XLU` 防守板块，避免与 `strong_xl` 重复计分 |
| 风格对比 | QQQ、IWM 小盘、RSP 等权标普、MTUM 动量、USMV 低波动、SPY 标普、DJI 道指。相对强弱仍减去 SPY，所以 SPY 自己这一行是 0 |

## 指标

只用完成日线；ETF 用拆股调整后的收盘价，不含分红。自定义篮子经 `app.data.baskets.build_basket_series` 统一走 `basket-v2` 截尾市值加权（`Capped-CW`，点时 `daily_pit_mcap_series` 消费 `filed <= d` 的 SEC 股本与拆股对齐因子，`source = 'basket-v2:capped_cw'`，并将最新 `Capped-CW` 权重落入 `etf_holdings`，抽屉始终按实时 `BuiltBasket` 权重展示）；当最新连续 `Capped-CW` 段不足 `MIN_CAPPED_CW_BARS`（`252` 交易日，覆盖 6M 收益、30 周 RRG 与 252 日伸展分位；若等权历史本身不足 252 日则取 `min(252, len(ew))`）或滞后于成员最新日线时，在**整条序列层面**回退至等权基准（`source = 'basket'`），绝不在序列中途拼接。v3.1 `TB-S2` 保留 `MEM / OPTX / SERV / AIDC` 旧键名以维持 URL/CLI/API 连续性（`SERV` 剥离电力至 `AIPOWER`、`AIDC` 扩容至 6 只，并全量升级 `basket-v2`），退役旧主题 ETF（`SKYY / CIBR / DTCR / GRID`）保留原日线与事件目录。`BuiltBasket.unverified_after_filing_members` 仅机械列出最新日线晚于最近一次 SEC 申报日的全部加权成员（财报空窗期内常态为非空，无法在下一份 10-Q/10-K 申报前自动探测窗口内拆股；`TB-S2` 暂不改变 HTTP/CLI 响应结构，预留供 `TB-S3` 视需要披露）。这些代码不从行情接口覆盖。

| 指标 | 计算与显示 |
| --- | --- |
| 区间收益 | 1 / 5 / 21 / 63 / 126 个交易日的涨跌幅，以及相对 SPY 的差值 |
| 位置 | 相对 50 / 200 日均线的偏离、距 52 周最高收盘的回撤。趋势标签：站上两条均线且 50 日线在 200 日线之上为"上升"，跌破两条为"下降"，其余为"震荡" |
| 相对成交量 | 当日成交量 ÷ 前 20 日均量；5 日均量 ÷ 20 日均量。不使用绝对成交额，因为它主要反映 ETF 规模，不反映资金方向 |
| 大单流向 | 长桥每日保存的大、中、小单流入流出；显示当日大单净额，有足够历史后显示 5 日累计。标注"按单笔大小估算"，不代表真实机构身份 |
| RRG | 周线（只用已收完的周），基准 SPY。RS = ETF ÷ SPY，用 14 周 EMA 平滑；RS-Ratio = 平滑后 RS ÷ 其自身 14 周均值 × 100（高于 100 为相对上升趋势）；RS-Momentum = RS-Ratio 的周变化（中心 100）。象限：领先 / 转弱 / 落后 / 改善，按顺时针轮动，滞后约 4–5 周。图上的名字用中文板块名，不用代码 |
| 进攻 / 防御 | 进攻组（XLK、XLY、XLC、SMH）等权相对防御组（XLP、XLU、XLV）等权的比值。页面顶部用近 1 周（5 个交易日）的变化，并注明比值是否站上自身 50 日均线 |
| 动量 / 低波动 | MTUM ÷ USMV。页面顶部用近 1 周的变化 |
| 伸展与波动分位卡（Wave 2C-2，纯描述性） | 客观中性命名 **Sector Stretch & Volatility Scorecard（伸展与波动分位卡）**，严格附 `evidence_status: "descriptive_only"`（`stretch-v1`）。严禁命名为“Fragility / 崩盘预警”，严禁设拟合权重、综合评分或 B 规则红灯告警。对全部 35 行（11 标准板块 + 17 核心赛道 + 7 风格对照）计算：`ext50_pct`（相对 50 日均线偏离 %）及自身点时分位、`ext200_pct`（相对 200 日均线偏离 %）及自身点时分位、`sigma_200d`（相对 200 日均线的总体标准差倍数 `ddof=0`）及自身点时分位、`rv20_pct`（20 交易日对数收益率样本标准差 `ddof=1` × $\sqrt{252}$ 年化已实现波动率 %）及自身点时分位、`rv20_rv60_ratio`（短中期波动率扩张比 `rv20 / rv60`，原始倍数 `×` 非百分比）、`rel63_pct`（按共同交易日对齐的 63 交易日相对 SPY 超额收益 %）。历史分位严格按 `≤ as_of` 扩展窗口中位秩计算，最小有效观测窗口 `252` 交易日（不足诚实返回 `null` / `N/A`，绝不补零），并披露各指标有效样本与统计起点（不同 ETF 上市起点不同，分位仅限自身历史对比）。自定义 2026 篮子（`MEM / OPTX / SERV / AIPOWER / AIDC / CYBERSEC / QUANTUM / ORBITAL / RETAIL`）显式带 `is_custom_basket: true` 与 `basket_caveat: "2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）"`，且仅在全成员上市窗口内计算分位；按 `as_of` 回放时先截断成员日线再合成篮子，确保零前瞻泄漏 |

**RRG 参数**：原版公式未公开，采用开源实现的通行近似，平滑和均值窗口初始取 14 周，至少 30 周历史才画，定义在 `domain/rrg.py`，带版本号（当前 `v1`）。另一种常见近似（RS 的滚动标准分）试过后不用：持续走强的板块标准分会走平，还在加速时就被判为"转弱"。用若干历史日期把 11 个 SPDR 板块的象限与 StockCharts 公开的 RRG 对照，基本一致才采用；不一致就调参并升级版本号，对照结果写入 `docs/research/rrg-calibration.md`。图上标准 11 默认打开周线，轨迹 2 周，可调 2 到 8 周。科技细分和风格默认日线，长度 3 个交易日，可调 3 到 20 日。这是显示范围，不改变象限计算。排名表各页签默认按 1 周相对标普排序，并在页签各自状态中保留排序列与 RRG 周期（切页签不再二次触发重渲染）。排名表上的象限仍是周线。自定义等权篮子在刷新写路径（`app.data.baskets.materialize_baskets`）中落库，`GET /api/screens/sectors` 严格只读。

## 页面

| 区域 | 内容 |
| --- | --- |
| 顶部 | 数据截止日。只留两张卡片：近一周进攻相对防御、动量相对低波动。各带 60 日迷你走势。等权和小盘不放在顶部，它们在"风格"那一页 |
| 排名表 | 三个页签：`核心赛道`（默认首页签，17 行 + 5 枚集群筛选胶囊 `全部` / `AI底座` / `软件前沿` / `消费防御` / `周期国防`，同步过滤排名表、RRG 与伸展分位卡）、`标准 11`、`风格`。排序只在当前页签内进行，不把三组合在一张表里排；`核心赛道` 支持 `Capped-CW` / `Median` 一键切换主排序口径。列：板块名（9 个自建篮子展示 2–3 字中文简称 `量子`/`网安`/`AI电力`/`航天`/`零售`/`服务器`/`光通信`/`存储`/`AI云`，悬停与抽屉保留完整规范代码与全称；真实 ETF 保留代码与中文名；附 `🔥情绪` 局部情绪警报与 `EW` 回退标注）、1 日 / 1 周 / 中位 1 周（`核心赛道`/`标准 11`）/ 1 月 / 3 月 / 6 月相对 SPY、广度（站上 EMA20 占比，`核心赛道`/`标准 11`）、距 52 周高点、相对成交量（1 日、5 日）、大单净额（自定义篮子覆盖率 `< 70%` 时保守置空并显示覆盖比如 `3/6`）、趋势标签、RRG 象限。顶部在 SPX 回调窗口激活时展示紧凑状态胶囊（下跌期 / 反弹期与跌幅/反弹度）。点表头排序，默认按 1 周相对 SPY，不按距 52 周高点。风格页包含 SPY 和道指，用来对照；SPY 相对自己是 0。持仓下钻覆盖 SSGA ETF、自定义篮子与标普 500 代理成分 |
| RRG 图 | 与排名表同一组页签（受 `核心赛道` 集群胶囊联动过滤），支持日线 / 周线及 `均衡`（默认，围绕 `100` 对称的 `asinh` 坐标，带十字轴数值刻度，避免高 Beta 前沿篮子将主群板块压成一团）/ `线性` 坐标一键切换。标准 11 默认周线，轨迹 2 周；核心赛道和风格默认日线，轨迹 3 日，可调 3 到 20 日。周线可调 2 到 8 周。9 个自建篮子标签用 2–3 字中文简称，真实 ETF 用代码，靠右自动向左翻转防裁切并做轻量防重叠避让。悬停显示完整代码、日期与坐标；点圆点等同于点表格对应行。表上的象限仍按周线 |
| 伸展与波动分位卡 | 位于排名表 + RRG 下方，与当前分组页签及 `核心赛道` 集群胶囊同步。默认按分组固定顺序展示（绝不默认按“最伸展”排序，仅支持用户点击表头排序与一键重置），采用单色中性序列条展示自身历史分位（严禁红绿预警色或阈值计数），有效样本不足 252 日显示 `N/A`，自定义篮子（9 只）醒目标注「2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）」；点击行联动打开同一详情抽屉 |
| 详情抽屉 | 点某行在桌面端右侧停靠展开（窄屏覆盖滑出），排名表位置不变。上半部分：该 ETF / 篮子的 K 线（50/200 日均线、成交量柱及 20 日均量线）和相对 SPY 的比值图，可切日周。下半部分：一行紧凑摘要（机构龙头数、情绪股数、站上 EMA20 广度、SPX 回调窗口状态、`🔥局部情绪` / `代理成分` 标）+ 三视图切换（`默认强弱` / `回调选股` / `资金与体量`）+ `隐藏 🔥 情绪股` 开关 + 全列点击升降序排序（`回调选股` 默认按 `resilience-v1` 阶段感知序排列）；每行按分层展示 `龙头` / `中坚` / `🔥情绪`、`中军` 流动性锚、规模档位（`L/M/S/u`）、事件跳空 `⚠` 与 `低置信` 披露，并保留悬停 `估值 →` 与非美股诚实标注。打开的标的记在网址里（`/sectors?symbol=OPTX`，兼容旧 `?etf=`）。Esc 关闭 |
| 板块解读 | 按需让 LLM 写轮动解读，引用的数值由代码核对（v0.3，随 LLM 分析加入） |

其他页面的联动：市场页的 XL 板块条显示各 ETF 自身涨跌，点击进入本页，不在市场页上列板块名单。K 线页页头显示该股所属板块 ETF 及其 RRG 象限（仅当它在某个 ETF 的前十大持仓中），点击打开该板块抽屉。

**颜色与缺项**：涨跌与相对强弱用红—灰—绿发散色阶。趋势标签单独上色：上升为绿，震荡为橙，下降为红。缺数据的格子不上色、显示"—"，并在行尾说明原因；表头显示"已计算 X / 共 Y"。大单空白表示没有这只 ETF 在最新交易日的长桥快照，不是大单净额为 0；最新资金分布日期不等于最新 SPY 交易日时，该格留空。长桥未连接时，大单列整列显示"未连接"。RRG 至少需要约 30 周历史，不足的 ETF 不画进图，象限显示"历史不足"。

## 接口与表

| 接口 | 用途 |
| --- | --- |
| `GET /api/screens/sectors` | 排名表（每行附纯描述性 `stretch` 伸展与波动分位卡及 `TB-S3` 向后兼容增量字段：`cluster`、`weighting_mode`、`median_1w/1m/3m`、`skew_gap_1w/1m`、`hype_share_1w`、`is_local_hype`、`spec_spread_1w`、`breadth_ema20_pct`、`breadth_sma50_pct`、`leader_count`、`spec_count`、`flow_coverage`）、顶层 `evidence_status` / `stretch_version` / `stretch_min_obs` / `tier_version` / `basket_version` / `resilience_version` / `tier_benchmark_status` / `tier_benchmark_warning` / `pullback_window`、RRG 坐标与轨迹、顶部摘要（复用 Memo v2 读缓存与有界代际分层缓存，严格只读零写盘） |
| `GET /api/screens/sector?symbol=` | 抽屉：ETF / 自定义篮子 / 标普代理成分图表数据、比值序列、顶层 `holdings_mode`（`issuer_official` / `custom_basket` / `curated_proxy`）/`purity_note`/`weighting_mode`/广度与情绪摘要/`flow_coverage`/`pullback_window`/`tier_benchmark_*`，以及逐行 `HoldingRow` 增量指标（`market_cap`、`tier`、`scale`、`confidence`、`flags`、`is_theme_anchor`、`adv20`、`adr20_pct`、`vol63_pct`、`rel_1w`、`rel_vs_sector_1m`、`d_atr`、`s50`、`rr`、`resilience_status`、`ema20_state`/`reclaim_ema20_date`、`sma50_state`/`reclaim_sma50_date`、`event_gap_flag`、`large_net_pct_dv`） |

所需数据表（`daily_bars`、`etf_holdings`、`flow_snapshots`、`financial_facts`、`edgar_submissions`、`earnings_calendar`）见 [data](data.md)。指标全部现算，代码在 `domain/sectors.py`、`domain/rrg.py`，以及 v3.1 新增纯域模块 `domain/constituent_tier.py`、`domain/baskets.py`、`domain/resilience.py`。

## v3.1 核心赛道底座（`TB-S1` / `TB-S2` / `TB-S3` / `TB-S4` 全链路落盘）

1. **双轴动态机构分层（`domain/constituent_tier.py`，`tier-v1`）**：
   - 全部锚定官方门槛与点时 SPX 横截面分位（`>= 90%` 覆盖门禁，R-7 线性插值，显式披露静态名单幸存者偏差；日线强制 `max_bar_lag_days = 5` 新鲜度门禁并按日去重，拦截停牌/退市过期行情），每月首个交易日重算，零固定美元硬阈值：
     - **规模轴 `Scale`**（`MCap20d` 近 20 日均市值，拆股对齐 `share_basis`，ADR 换股比折算）：`M_in = max($22.7B, SPX_P25)`、`L_in = max(SPX_P75, M_in)`，单调降级滞回 `L_out = max(0.8 * L_in, M_in)`、`M_out = 0.8 * M_in`（允许单步 `L → S`）；微盘 `u`（`< $5.8B`）作为 `S` 内无状态子标不参与滞回。
     - **基本面脆弱 `FundWeak`**（严格 `filed <= as_of`）：非金融股采用严格 Kleene 三值逻辑评估 `[(NI_TTM <= 0 OR OpInc_TTM <= 0) AND FCF_TTM <= 0] OR (Rev_TTM <= 0.02 * MCap20d)`；金融股（SIC `6000–6799`）走 `financial_ni` 分支 `(NI_TTM <= 0) OR (Rev_TTM <= 0.02 * MCap20d)`（银行缺 `Revenues` 时按 `NI_TTM` 单独判定；REIT 6798 附加 `reit_ni_caveat`）；`20-F` 滞后标 `foreign_lag`（18 个月内有效）；缺财报标 `unknown` 并回退纯市场判定 `Spec_mkt = HighVol AND (Turnover20 >= SPX_P90)`（`confidence = "low"`，且仅作低置信度兜底并强制附 `data_lag_or_unknown` 标识）。
     - **相对高波动 `HighVol`**：`Vol63 >= SPX_P90` 触发，回落至 `< SPX_P75` 解除。
     - **顺序判定**：① `speculative`（`FundWeak AND HighVol`）→ ② `leader`（`Scale == L AND NOT FundWeak`，绝不因 `HighVol` 降级）→ ③ `core_mid`（其余）。
     - **中性「中军」资金锚（`is_theme_anchor`）**：主题内 `ADV20 >= $100M` 且有效市值标的按 `rank_mcap + rank_adv` 取前 `1–2`（`N <= 4` 取 1，否则取 2），不排除 `speculative` 以保留前沿主题资金锚可见性。
2. **主题强度双线与反扭曲诊断（`domain/baskets.py`，`basket-v2`）**：
   - **`Capped-CW`（截尾市值加权）**：每日按前一日点时市值 `MCap_i(t-1)` 计算权重，上限 `c = min(1.0, max(0.20, 2.0 / n_valid))` 经精确水填充求解，强制 `>= 70%` 成分计数覆盖门禁（`n_valid / n_listed >= 0.70` 且 `n_valid >= 2`，分母计入截至 `t-1` 已上市的全部配置成员，避免个股缺日线/停牌绕过覆盖门禁；不足则断开分段重置 `segment_id`，严禁静默插补或中途切回等权）。
   - **`Median`（典型个股中位数）**：按 `1D/1W/1M/3M/6M` 窗口起止累计收益取横截面中位数（严禁连乘日度中位数）。
   - **反扭曲诊断与板块广度**：`skew_gap_1w/1m`（`ew_mean - ew_median`）、有界正向贡献占比 `hype_share_1w = Σ_{spec} max(r_i, 0) / Σ_{all} max(r_i, 0)` ∈ `[0, 1]`（防零分母爆炸，同时保留 `hype_share_signed_1w` 诊断），叠加严格剔除当周的近 52 周历史周收益波动率显著性门禁（`ew_mean_1w >= 1.0 * σ_w`，`>= 40` 周样本，防当周暴涨自通胀分母）后方点亮 `is_local_hype`；另附 `spec_spread_1w` 及有界预热 `EMA20`/`SMA50` 板块内部广度。
3. **Beta 无关大盘回调抗跌与反弹修复（`domain/resilience.py`，`resilience-v1`）**：
   - **统一 SPX 回调窗口**：因果状态机识别近 63 交易日峰谷并满足 `D_m <= -2.0 * ATR%_SPX(T_H)` 时激活；激活后冻结 `T_H` 直至 `SPX >= SPX[T_H]` 或满 `126` 交易日（消除跨 63 日滚动峰漂移）；`phase == "rebound"` 为非锁存状态，当且仅当 `t > T_L` 且 `U_m >= 1.0 * ATR%_SPX(T_H)` 时生效，若 SPX 回落至距 `T_L` 不足 `1.0 * ATR%` 则自动退回 `"drawdown"` 并置 `rr = None`（永久阻断微弱反弹 `RR` 分母爆炸）。
   - **透明三指标与状态防呆**：`d_atr = ln(C_i[t]/C_i[T_H]) / ATR%_i(T_H)`（冻结 `ATR20(T_H)`，201 日有界预热）、`s50 = (C_i[t] - SMA50_i[t]) / ATR20_i(T_H)` + 显式 `ema20_state/sma50_state`（`never_broke | reclaimed | below`）与收复日、`rr = (U_i / |D_i|) / (U_m / |D_m|)`（仅在 `normal` 组且 `D_i <= -1 ATR` 时计算，`β` 精确约消为 `1.00`）；`held_plus / held` 同时校验当前站位与全窗口 `[T_H, t]` 路径回撤（`pre_trough_mdd_atr > -2.0` 且 `post_trough_mdd_atr > -2.0`），谷底后补跌或盘中破位 `-2 ATR` 者一律降级为 `broke_after_trough`；`event_gap_flag` 覆盖窗口内财报日与 `max(|O/C_prev-1|, |C/C_prev-1|) >= 15%` 跳空。
   - 离线两项实证核验结论详见 [sectors-v2-calibration.md](../research/sectors-v2-calibration.md)。

## 完成标准

- 顶部只有两张卡片：近一周进攻相对防御、动量相对低波动。
- 三个页签各自排序，互不混在一张表里。
- 没有最新交易日快照的大单格为空，不显示 0。
- 全部 `SECTOR_ETFS`（21 只直连 ETF）与 9 只自定义篮子的收益、位置和相对成交量与手工计算一致。
- RRG 象限在对照日期上与 StockCharts 基本一致。
- 抽屉列出前 15 大持仓和相对强弱，不再跳到别的页面。

## 待定

- RRG 最终参数：第一次对照写在 [rrg-calibration](../research/rrg-calibration.md)，还没对齐，参数仍是 v1。
- 进攻组和防御组的成员：先按上表使用，看一段时间后再调整。
