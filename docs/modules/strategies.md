# 声明式量化策略验证引擎与 `target_exposure/1` 只读契约（v3.3 · `strategy-v1.0`）

> **开源纯净与跨平面边界声明**：本模块 100% 面向独立开源纯软件引擎 `tradingboard`（零个人账户、零券商凭据、零持仓/股数/美元金额、零自动下单、零后台无人值守循环）。文中除公开市场基准与宏观序列（`SPX / NDX / SPY / QQQ / US3M / VIX / VIX3M`）外，全部标的与事件示例一律采用 **100% 合成代号**（`ETF_BROAD`、`ETF_SECTOR_A`、`SYNTH_VOL_INVERSION`）。

---

## 1. 用户结果

在现有 Events Protocol v2.1（固定前瞻窗口离散事件收益检验）基础上，补齐两类纯研究级量化验证能力与一条单向只读信号契约：

1. **事件组合为目标暴露规则（Event Composition）**：将最多 `2` 个已通过 Events Protocol v2.1 Dev + FDR 校验的正交事件（风险预警 / 机会窗口）与确定性技术原语组合为阶梯或连续目标暴露路径，检验完整净值曲线、回撤改善与换手磨损。
2. **美股日频低频 CTA / 择时策略验证**：在公开可交易宽基/板块 ETF（或 `N ≤ 50` 标的池）上，验证封闭声明式规则在扣除双边佣金、点差与滑点后，相对**暴露匹配静态基准（Benchmark B）**是否具备统计显著性与样本外非矛盾性。
3. **无状态只读信号读回（`target_exposure/1`）**：向人工或外部消费工作区提供确定性、可复现、失败闭环（fail-closed）的归一化目标暴露序列与客观技术参考止损位，下游自行决定影跑、仓位换算与人工确认流程，永不回写 `tradingboard`。

**v1 显式非目标**：不做自由表达式 AST / 遗传编程（GP）因子挖掘、不做机器学习模型训练或全市场 500+ 股票横截面自动选股、不做加密货币/盘口撮合/日内高频/期权定价回测、不做账户管理与自动下单。

---

## 2. 页面

**维持顶栏 3 核心工作台不变**（`市场` / `估值台` / `事件研究`，热键 `1–3`；暂不新增第 4 顶层工作台，也不改动现有路由名以保护 `verify-tradingboard` 基线）。在 `/events`（事件研究工作台）内新增第 4 子页签 **`策略验证`（`?view=strategies`）**：

- **策略规格定义卡**：不可变语义参数、`spec_hash`、`objective_enum`、锁定 `event_spec_hash` 的上游血缘与适用宇宙标签（如 `etf_tradeable` / `untradeable_index` / `survivorship_unverified`）。
- **Stage A vs. Stage B 双曲线 & Reality Gap 瀑布图**：同一权重路径 `w_t` 下的无摩擦与含摩擦净值对照、算术精确可加的摩擦瀑布（`Stage A → 佣金 → 点差 → 滑点 → Stage B`）、年化换手率与保本摩擦倍数（`>= 2.0×` 闸门）。
- **双基准记分卡**：Benchmark A（买入持有全收益背景）vs. **Benchmark B（分窗暴露匹配静态组合）**、`ΔUlcer` / Martin Ratio / 主动 Lo(2002) 夏普、Politis-Romano 平稳块自助 95% CI、3 折 Purged WF、`±20%` 参数高原与两级 FDR / DSR 诊断。
- **逐轮危机解剖表**：固定列出 `2000–02`、`2008`、`2011`、`2018Q4`、`2020`、`2022` 各轮触发状态、相对满仓少跌百分点、回补耗时、震荡期假信号磨损、`n_bear_episodes` 及 `synthetic_tr` 上下文标识。
- **晋升审核与试验账本**：复用与 Events 同等级的二次确认与服务端四重 `HTTP 409` 硬锁，展示 4 触发器不可篡改 `strategy_trials` 哈希链完整性与血缘 OOS 查看剩余次数。

---

## 3. 规则与计算（`STRATEGY_VERSION = "strategy-v1.0"`，`STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.0"`）

全部核心领域模块（`domain/verify_core.py`、`domain/total_return.py`、`domain/strategy_spec.py`、`domain/strategy_primitives.py`、`domain/strategy_engine.py`、`domain/strategy_validation.py`）严格遵守：**100% 纯 Python、零 `pandas`/`numpy`、零 I/O、零 `adjclose`、符合 `BARE_IF_LIMIT = 0`**。

### 3.1 `verify_core` 分层复用

将 `domain/events_validation.py` 中的通用协议原语无行为变更下沉至 `domain/verify_core.py`，Events 与 Strategy 分层共享：

| 层级 | 共享核（`domain/verify_core.py` · 纯 Python 零 I/O） | Events 专属（`domain/events_validation.py`） | Strategy 专属（`domain/strategy_validation.py`） |
| :--- | :--- | :--- | :--- |
| **协议不变量与共享类型** | `canonical_json` / `canonical_spec_hash`、`compute_data_fingerprint`、`derive_perm_seed`、`effective_embargo_sessions`、`FINAL_OOS_START = "2022-12-01"`、`DEFAULT_EMBARGO_DAYS = 21`、OOS `<= 3` 次查看与 `182` 日固定复检步进（`compute_insufficient_oos_recheck_after`）、`CRISIS_WINDOWS`、`MACRO_CYCLE_BUCKETS`、高原/WFE 常量与状态类型（`FoldStatus` / `CrisisStatus` / `PlateauStatus` / `CycleBucketResult` 等） | 既有事件协议常量与版本兼容映射（`v2.0` / `v2.1` 逐字节不变） | `STRATEGY_PROTOCOL_VERSION`、血缘 OOS 新鲜尾起点规则 |
| **统计与检验原语** | `norm_cdf` / `norm_ppf`、两级 Simes + BH + BB FDR（`evaluate_simes_bh_fdr`，`q <= 0.10`）、DSR（`compute_deflated_sharpe_ratio`）、确定性 Bootstrap 95% CI（`compute_bootstrap_ci`） | 聚类独立轮次抽出、`RegimeBaselineTable`、`Stars-and-Bars` 非重叠置换，以及与离散轮次耦合的 3 折 WF / 单危机剔除 / `compute_walk_forward_efficiency` / `evaluate_cycle_breakdown` | 分窗 Benchmark B、枚举/早停环形时间平移、单标的离散阶梯 Spell-Shuffle、Politis-Romano 1-D 块自助 95% CI、Bartlett 核 Lo(2002) 夏普修正、抄底随机买入置换、连续暴露 3 折 WF / 危机解剖与非矛盾 OOS 裁决 |
| **持久化账本（存储层 `db.py` / `store.py`）** | 4 触发器不可篡改哈希链 SQLite 规范（`no_update` / `no_delete` / `family_immutable` / `append_only_insert`，属存储层实现，`v3.3-p2b` 落地 `strategy_trials` 时严禁改动既有 `event_trials` 触发器文本） | `event_trials`（不动既有迁移与历史行） | `strategy_trials`（Migration #20 独立新表） |

### 3.2 分红事实、两段式全收益核算与 `US3M` 硬闸门（`domain/total_return.py`）

1. **只存不可变分红事实，绝不存派生 `adjclose` 或累积 `tr_factor`**：
   - `daily_bars` 保持拆股调整、不含现金分红的原始可交易价基准（零改动）。
   - Migration #19 新增 `dividends(symbol, ex_date, cash_amount, source, fetched_at)` 与配套 `dividend_coverage(symbol, synced_from, synced_to, source, fetched_at)`（区分「已同步但零分红 ETF」与「从未同步」），采集自 Yahoo v8 `events=div,split`（与 `daily_bars` 同请求同拆股基数；同 `ex_date` 多笔派息求和入库、普通 `INSERT` 禁 `OR REPLACE`；Yahoo 拆股自愈时原子重刷，Massive 拆股自愈时原子清空待重同步）。不从 `adjclose` 反推分红，不存随未来分红不断改写全历史的累积复权系数（确保历史 `data_fingerprint` 永久稳定可复现）。
   - **硬禁令**：单测门控禁止 `adjclose` / `adjClose` / `adj_close` 代码标识符或非文档字符串字面量出现在 `backend/app/` 中（根绝 `open_t / adjclose_{t-1}` 跨尺度混合导致的逐日隔夜收益系统性高估）。
2. **两段式 `next_open` 精确撮合公式（全在原始交易价尺度，含收盘漂移持仓与第 0 日全现金起步）**：
   - **第 0 日起步**：评估窗首日 $d_0$ 收盘时净值为 $1.0$、全现金（$w_{i,0}^{\text{close}} = 0$），在 $d_0$ 收盘确立的目标权重 $w_1$ 于 $d_1$ 按选定撮合口径建仓并承担真实建仓换手成本。
   - 信号于交易日 $t-1$ 收盘确立，于交易日 $t$ 开盘执行调仓；隔夜段严格使用 **$t-1$ 收盘自然漂移后的实际持仓权重** $w_{i,t-1}^{\text{close}} = w_{i,t-1}(1+r_{\text{id},i}(t-1)) / G_{\text{id}}(t-1)$（绝不误用未漂移目标权重 $w_{i,t-1}$ 导致隐形零成本收盘再平衡，亦绝不将新权重 $w_{i,t}$ 提前套用到隔夜跳空）：
     $$r_{\text{on},i}(t) = \frac{O_{i,t} + D_{i,t}}{C_{i,t-1}} - 1, \qquad r_{\text{id},i}(t) = \frac{C_{i,t}}{O_{i,t}} - 1$$
     其中 $D_{i,t}$ 为 `ex_date == t` 的每股现金分红合计（非除息日为 `0`）。
   - 组合经过隔夜段后，各资产权重漂移至 $w_{i,t-1}^{\text{drift}} = w_{i,t-1}^{\text{close}}(1+r_{\text{on},i}(t)) / G_{\text{on}}(t)$，开盘调仓风险资产双边合并换手为 $\text{turnover}_t = \sum_i \lvert w_{i,t} - w_{i,t-1}^{\text{drift}} \rvert$（全仓从 A 切至 B 记 `2.0`）。
   - **Stage A（无摩擦）**：
     $$r_{\text{port}}^{\text{A}}(t) = \underbrace{\left[1 + \sum_i w_{i,t-1}^{\text{close}} r_{\text{on},i}(t) + \left(1 - \sum_i w_{i,t-1}^{\text{close}}\right) c_{\text{on}}(t)\right]}_{G_{\text{on}}(t)} \underbrace{\left[1 + \sum_i w_{i,t} r_{\text{id},i}(t)\right]}_{G_{\text{id}}(t)} - 1$$
   - **Stage B（同权重算术摩擦扣减）**：使用与 Stage A **完全相同的 $w_{i,t}$**，按算术方式每日基于前收权益基数扣除双边摩擦（保持 Stage B 日收益对摩擦倍数 $m$ 严格线性）：
     $$r_{\text{port}}^{\text{B}}(t) = r_{\text{port}}^{\text{A}}(t) - \text{turnover}_t \cdot \frac{\text{commission\_bps} + \frac{1}{2}\text{spread\_bps} + \text{slippage\_bps}}{10000}$$
   - **Reality Gap 双表披露**：(a) **算术精确可加表**：$\sum r_A - \sum r_B = \sum c_{\text{comm}} + \sum c_{\text{spread}} + \sum c_{\text{slip}}$（残差显式披露并断言 $\le 10^{-12}$，绝不把残差强塞末项）；(b) **复利净值表**：披露 $E_A / E_B$、双 CAGR 与 $\ln E_A - \ln E_B$，并按固定费率占比 $s_k = \text{rate}_k / \text{one\_way\_rate}$ 做顺序无关归因（显式标注归因口径，不宣称与算术表直接对账）。
3. **`next_close` 撮合公式与禁止回测内切换口径**：
   - 当 `execution.fill_convention == "next_close"` 时，信号于 $t-1$ 收盘确立，于 $t$ 日收盘调仓（完整 1 日收盘滞后）：整日收益 $r_{\text{cc},i}(t) = (C_{i,t} + D_{i,t}) / C_{i,t-1} - 1$ 严格按旧权重 $w_{i,t-1}^{\text{close}}$ 计提，收盘漂移后按 $\lvert w_{i,t} - w_{i,t-1}^{\text{drift}} \rvert$ 扣摩擦。
   - `fill_convention` 必须在 `StrategySpec` 中对整次回测统一声明（`"next_open"` 或 `"next_close"`），**严禁在同一次评估中按日自动切换撮合模型**。选择 `"next_open"` 时，评估窗口内**每一交易日**均须满足 `has_real_open(bar) == True`（有限正 OHLC 且 `high > low`，过滤 2010 年前 FRED 平棒同时放行合法十字星），否则直接 fail-closed（`ValueError` / HTTP `422`）。
4. **全收益 vs. `US3M` 现金计息硬闸门与债市假期定盘计息**：
   - **Fail-Closed 硬闸门**：当 `execution.cash_yield == "US3M"` 时，若任一目标标的缺少连续覆盖评估区间的分红事实核验（`return_basis == "total_return"`），直接拒绝（`ValueError("total_return_required_for_cash_yield")` / HTTP `422`）。未接入全收益的标的仅允许 `cash_yield == "none"` 并显式标注 `price_return_only`。
   - **货币市场定盘计息（Act/365）**：现金端按最新可用 `US3M` 定盘利率在隔夜段按完整跨自然日间隔计提 $c_{\text{on}}(t) = (y_{\text{last}} / 100) \times (\Delta \text{calendar\_days} / 365)$（加权在 $t-1$ 收盘漂移后现金权重 $1 - \sum_i w_{i,t-1}^{\text{close}}$ 上；`next_open` 日内段 $c_{\text{id}}(t) = 0$，即开盘调仓新释放或新占用的日内现金当日不另计息，符合美股日频货币市场计息惯例）。为兼容美股开市而美债休市的哥伦布日/退伍军人节，允许定盘日滞后 `<= 5` 个自然日（超过 `5` 个自然日即 fail-closed）。**该规则仅适用于现金利率计息，不属于市场行情/信号沿用前值**；若 `US3M` 被用作策略信号原语输入，仍强制遵守 FRED `T+1` 因果滞后。
5. **基准分层、Pre-1993 历史与幸存者偏差门禁**：
   - **可交易 ETF 优先**：`SPX` / `NDX` 等现金指数标记 `untradeable_index`，Stage B 实证与晋升要求可交易公开 ETF（如 `SPY` / `QQQ` / `XL*` / 行业 ETF）并在整个评估窗具备真实开盘价。
   - **Pre-1993 `SPX` 与 `^SP500TR`**：Yahoo `^SP500TR`（1988+，无真实开盘价）仅作为离线交叉校验夹具（重叠期跟踪 `SPY` 全收益误差在费率 + 20 bp/年内）。1993 年前 `SPX` 用 Shiller 月频股息率按月内交易日均匀摊销并打标签 `data_tier = "synthetic_tr"`，**仅可用于背景展示与危机解剖表，严禁计入 Stage B、OOS 或晋升裁决**。
   - **单票池幸存者偏差**：v1 **可晋升宇宙限定为公开可交易 ETF 池（`N ≤ 50`）**；用户人工指定的当前单股列表允许探索试算但强制打 `survivorship_unverified` 告警并默认阻断 `promotable`（待未来接入点时成分表后放开）。

### 3.3 封闭声明式 `StrategySpec`（`schema_version = "strategy/1"`）与原语

`domain/strategy_spec.py` 沿用 `domain/dossier.py` 规范采用 **100% 纯 stdlib 不可变 dataclass 与手写闭集解析器（零 Pydantic）**；`screens/strategies.py`（`v3.3-p3`）仅在 OpenAPI 边界镜像 Pydantic v2 `extra="forbid"` 模型并由单测锁定字段与枚举一致。纯展示字段（`name` / `description` / `category`）排除在 `semantic_spec_dict → spec_hash` 之外并禁含交易指令词与本机绝对路径；**主目标 `objective_enum`（`risk_adjusted` | `drawdown` | `dip_buy`）与 `return_basis`（`total_return` | `price_return_only`）必须预注册并纳入 `spec_hash`**（禁止缺分红时静默回退原始价；分红覆盖须贯穿 `[anchor, end]`）。规范哈希前先显式填满全部默认值、按声明类型强制定型（拒绝超 10 位小数）、大写标的并对交换律节点（`and` / `or` / `k_of_n` / `vote_ladder` / `universe`）按规范子哈希排序，防止重排逃逸 409 锁与 OOS 预算；可调实数参数锁定为粗粒度离散格（暴露阶梯步长 `0.05`、`k_atr ∈ {1.5..4.0}`、阈值整百分点）。

#### 统一管线
```text
signals (9 封闭纯函数原语，全部严格 <= t 因果；`regime` 管组合级暴露阶梯，`selection` 管单腿准入/Top-K)
  → combine (AND / OR / NOT / 等权 k-of-n / vote_ladder，严禁可拟合实数权重；含 persist_days / min_hold_days / cooldown_days)
  → exposure_ladder (离散状态/票数 → 归一化暴露 [0.0, 1.0]，步长 0.05)
  → sizing (single_asset | equal_weight | inv_vol | vol_target | atr_risk，先截断 clip 至 max_single_weight 余量留现金，再施加止损/冷却掩码；v1 暂缓 rebalance_band)
  → stops (none | atr_trail [单腿] | fixed_dd_stop [组合级单轮持仓峰值])
  → execution (与 `total_return.advance_session` 共享同一单步核算引擎；Stage A 无摩擦 vs Stage B 同权重算术摩擦扣减)
```

#### 9 个封闭原语目录（`domain/strategy_primitives.py`）
所有原语严格使用 `math.fsum` 与交易日索引，窗口内任一缺失返回 `None`（不补零、不沿用前值），严格比较（`>`，平局为 `False`），并强制配备 **10× / 随机 / 未来分红 / 单日 `t+1` / 上游事件未来篡改负向单测 + 当日 `t` 正向对照 + 尺度不变性（`c > 0`）测试**。除 `atr` 留在原始可交易价尺度外，其余 7 个价格原语在 `return_basis == "total_return"` 下统一运行于严格因果前推全收益指数（$TR_0 = 1.0, TR_t = TR_{t-1}(C_t + D_t)/C_{t-1}$，仅依赖 $\le t$）：

1. `close_above_sma(window)`：收盘价（TR）严格大于近 `N` 日均线
2. `ema_cross(fast, slow)`：双指数均线（`SMA_n` 起种，$\alpha = 2/(n+1)$，`EMA_fast > EMA_slow`）
3. `tsmom(lookback, skip_days=0)`：时间序列动量（$P_{t-k}/P_{t-L} - 1 > 0$）
4. `donchian_breakout(entry_n, exit_n)`：v1 仅用收盘价的有状态锁存（latch，严格对比前窗 `[t-n..t-1]` 不含当日 `t`，长/空仓二态）
5. `realized_vol(window)`：近 `N` 日对数收益样本标准差年化（`ddof=1`, `×√252`, `%`），支持固定整百分点阈值或**滚动窗口 `pct_lookback` 因果分位**（弃用扩张分位，消除上市日依赖）
6. `atr(window)`：原始可交易价尺度 Wilder 平滑真实波幅（前收减除息 $TR_t = \max(H-L, |H-(C_{t-1}-D_t)|, |L-(C_{t-1}-D_t)|)$，平棒返回 `None`；用于止损、风险定容及无量纲 `ATR/C` 信号）
7. `drawdown_from_high(window)`：相对过去 `N` 日高点回撤（`<= 0` 百分比，与 `events._precompute_rolling_drawdowns` 逐值一致，触发 `dd <= threshold_pct` 且 `threshold_pct < 0`）
8. `rel_strength(benchmark, window)`：对数比动量 $\ln(P_t/P_{t-n}) - \ln(B_t/B_{t-n})$（基准与标的同复权口径；`top_k` 横截面选股归属 `selection` 阶段，平局按代码升序）
9. `event_ref(event_key, event_version, event_spec_hash, events_version, hold_days, exit_event_ref=None)`：Merkle 锁定上游事件窗（`0 <= idx(t) - idx(trigger) < hold_days`，新触发顺延，同日 `exit_event_ref` 优先于入场，上游 `insufficient_data` 传播为 `None`）

#### 止损状态机不变量
- **`atr_trail`（单腿所有权）**：严格在**原始可交易价尺度（`split_adj_div_unadj`）**计算；遇除息日 `ex_date == t` 先下调高水位（`hwm ← hwm - D_t`），按昨日已发布参考位 $L_{t-1} - D_t$ 以当日收盘价触发（$C_t < L_{t-1} - D_t$），未触发则更新 `hwm = max(hwm, C_t)` 并发布 $L_t = \text{hwm} - k \cdot \text{ATR}_t$；输出 `reference_stop` 必须带 `level_raw`、`hwm_raw`、`trigger_basis = "close"`、`price_basis_enum = split_adj_div_unadj`、`valid_for_session == signal_for_session`、`atr_value`、`atr_window` 与 `k_atr`，**严禁输出全收益尺度止损价**。
- **`fixed_dd_stop`（组合级所有权，单轮持仓峰值）**：回撤触发基准严格锁定在 **Stage A 净值**（单轮持仓 episode 峰值，冷却重入时重置为当时 $E_{A,t}$，防止全历史高点与 `US3M` 计息永久锁死策略），**严禁读取 Stage B 净值**（由 AST 静态测试与高费率不变性单测双重锁死）。

#### `event_ref` 血缘与防二次过拟合硬约束
1. **Merkle 版本锁定**：`(event_key, event_version, event_spec_hash, events_version)`（含可选 `exit_event_ref`）全部写入策略 `spec_hash`，策略不可覆写事件参数。
2. **数量与正交上限**：单策略最多引用 **`<= 2` 个 `event_ref`**；自动调用 `events.py` 的 `category` / `hypothesis_family` / `reading_roots` 正交检验并将策略自身价格原语映射至因子根；同源共线引用在 `k_of_n` / `vote_ladder` 投票中**直接拒绝**（`collinear_event_in_vote`），在 `and` / `or` 树中放行并发出 `collinear_event_warning`。
3. **上游 Dev + FDR 前置**：被引用事件必须在 `event_trials` 中具备通过 Dev + FDR 的有效记录（不强制已晋升，以便保留未窥探 OOS 尾部）。
4. **探索期物理截断**：`explore` 模式下数据加载层强制物理截断至 `FINAL_OOS_START - embargo`，同时作用于上游事件评估与策略原语（绝不仅靠隐藏得分）。
5. **血缘合并试次与共享查看预算**：DSR 试验总数 `N = 策略家族试次数 + 全部引用事件家族试次数`；封存 OOS 查看预算 `<= 3` 次跨血缘共享。
6. **新鲜尾 OOS（Fresh-Tail OOS）**：若任一引用事件家族已执行过 OOS 窥探（`promote_check` 且 `dev_pass = 1 ∧ fdr_pass = 1`），策略 OOS 起点按**交易日步进**顺延至 `max(idx(FINAL_OOS_START), last_peek_oos_end_idx + 1 + embargo)`；若任一上游窥探行 `oos_end IS NULL` 则直接 fail-closed（`lineage_peek_end_unknown`）；尾部不足则诚实返回 `insufficient_oos` 并走 182 日固定复检步进。

### 3.4 策略验证协议 v1（`domain/strategy_validation.py`）

0. **服务端假设族派生与 `dev_pass` 显式合取**：
   - `hypothesis_family` 由服务端按语义规格确定性派生为 `strategy:{objective}:{'+'.join(sorted(price_factor_roots ∪ ref_event_families))}`，严禁客户端自选族名逃逸两级 FDR。
   - **`dev_pass` 显式合取**：同时满足 Dev 活跃度门禁 ∧ $p_{\text{family}} \le 0.10$ ∧ 3 折 Purged WF `>= 2/3` 折通过 ∧ 4 窗危机 LOCO 全部 `> 0` ∧ `±20%` 参数高原 `∈ {pass, not_applicable}`（全部非重复变体 `> 0` 且 `>= 0.50 × base`）∧ Stage B 净主动指标 `> 0` ∧ 保本摩擦倍数 `>= 2.0×` ∧ `drawdown` 专属约束（`ΔUlcer > 0` 且 `CAGR_B - CAGR_strat <= MAX_CAGR_GIVEUP_PP`），其中协议常量 `MAX_CAGR_GIVEUP_PP = 1.0` pp/yr（随 `STRATEGY_PROTOCOL_VERSION` 锁定）。
1. **Dev 活跃度前置门禁与 Schmitt 切换口径**：
   - 围绕被评窗实现均值 $\bar{e} = \text{mean}_t(\sum_i w_{i,t})$ 施加 Schmitt 迟滞带 $\delta = 0.05$（高态 $e_t \ge \bar{e} + \delta$，低态 $e_t \le \bar{e} - \delta$，带内保持，首次定态不计切换；`round_trips = floor(switches / 2)`）。
   - Dev 区间须满足 $\bar{e} \in [0.10, 0.95]$ 且 `round_trips >= 10`（`dip_buy` 另须投放段数 $K \ge 10$），否则判定 `insufficient_dev` / `exposure_out_of_band`（明确 v1 验证**择时型**策略，常年满仓纯轮动因 $\bar{e} > 0.95$ 暂不支持）。
2. **双基准体系（暖启动 + 逐资产均值权重）**：
   - **Benchmark A（满仓买入持有全收益）**：单标的为该标的满仓；多资产为满仓静态 $\bar{w}_i / \bar{e}$ 日频再平衡组合（与 $B = \bar{e} A + (1-\bar{e})\text{cash}$ 成分一致），仅作背景展示及 `drawdown` 目标 OOS `>= 10%` 回调判定基准。
   - **Benchmark B（真门槛 · 分窗逐资产暴露匹配静态组合）**：在**每一个被评估窗口内**（全 Dev、3 折 WF 各折、4 窗 LOCO、OOS 段）按策略自身该窗实现逐资产均值权重 $\bar{w}_i = \text{mean}_{t \in W}(w_{i,t})$（$\sum_i \bar{w}_i = \bar{e}$，在全部行置换零假设下严格不变）构造每日再平衡静态组合，采用 `[a-2..b]` 暖启动并仅计分 `[a..b]`（消除窗首建仓偏差），Stage B 同步计提漂移再平衡摩擦；多资产均匀 $\bar{e}/N$ 仅作诊断行 `selection_tilt_attribution`。OOS 段另附基于 Dev 计分窗 $\bar{w}_i^{\text{Dev}}$ 的敏感性诊断行（若校验 #2 变号则打标 `benchb_dev_wbar_sign_flip`）。
3. **预注册主检验统计量（绑定 `objective_enum`，全部在 Stage A 上计算）**：
   - `risk_adjusted`：相对 Benchmark B 的 Newey–West / Bartlett HAC 主动夏普 `sr_hac`；
   - `drawdown`：Martin Ratio 改善 `MR(strat) - MR(B)`（沿用 `strategy_engine._martin_ratio`，若 `CAGR_B <= 0` 或 `Ulcer <= 1e-12` 则为 `None`），辅以 Stage B 约束 `ΔUlcer = U_B - U_strat > 0` 与 `CAGR_B - CAGR_strat <= 1.0 pp/yr`；
   - `dip_buy`：年化算术主动收益 `252 · mean(d_t)`。
4. **三类匹配零假设（统一不变量 N0：Stage A 行置换 + 固定 Benchmark B）**：
   - **Null 1（主零假设 · 环形时间平移 Circular Time-Shift）**：在合法平移集 $s \in [252, T_W - 252]$ 上使用与 `advance_session` 代数等价的 `math.sumprod` 精准核（单测锁误差 `<= 1e-12`）联合平移全部资产目标权重，`B_shift_max = min(|S_valid|, 5,000)` 无放回确定性采样并结合 **Besag–Clifford 顺序早停**（达 `10` 次超越即停，有效保守 p 值 `(k+1)/(n+1)`）。
   - **Null 2（条件零假设 · 区间洗牌 Spell-Shuffle，B = 5,000）**：**仅当 `exposure_is_discrete_ladder == True`**（`N == 1` 且 `single_asset`）时启用，严格保持每个极大常值 `(level, length)` 区间对并结合 Besag–Clifford 早停；其余显式标 `not_applicable`。
   - **Null 3（`dip_buy` 专用 · 投放段重排 Deployment Relocation，B = 5,000）**：仅当 `objective_enum == "dip_buy"` 时启用，以 `e_base = min_t e_t` 提取全部 `e_t > e_base + 0.025` 极大连续投放段（保留多资产目标权重与长度，要求 `K >= 10`），用 Stars-and-Bars 非重叠随机安放至空闲槽并结合早停。
   - **送入两级 FDR 的家族 p 值**：取全部适用零假设的保守交并检验值 $p_{\text{family}} = \max(p_{\text{applicable}})$，Dev 门槛 `p_family <= 0.10`，并输入 `verify_core` 两级 Simes + BH + BB FDR（`q <= 0.10`）。
   - **Politis–Romano 平稳块自助法（B = 2,000，固定平均块长 `BOOTSTRAP_MEAN_BLOCK = 40`）**：采用双倍前缀和 $O(B \cdot T / L)$ 精准实现，在 Stage B 净主动日收益 $d_t^B$ 上输出年化主动收益 95% CI（pp）。
5. **Stage B 确定性 Reality Gap 闸门**：
   - Stage B 相对计费 Benchmark B 的净主动目标指标严格 `> 0`；
   - **保本摩擦倍数 `>= 2.0×`**：因同权重算术扣费使 $r_B(m)_t = r_{A,t} - m \cdot c_t$ 严格线性，`risk_adjusted` 与 `dip_buy` 采用解析闭式 $m^* = a / b$（$a = \overline{r_{A,\text{strat}} - r_{A,\text{benchB}}}, b = \overline{c_{\text{strat}} - c_{\text{benchB}}}$；当 $b \le 0$ 且 $a > 0$ 时标 $+\infty$；不做非单调夏普二分）；`drawdown`（Martin Ratio）在固定网格 $m \in \{0, 0.25, \dots, 4.0\}$ 上扫描首败下界。
6. **Lo(2002)-style Newey–West / Bartlett HAC 夏普、Mertens SE 与策略本地 DSR**：
   - 统一采用 $1/T$ 分母自协方差保证长程方差半正定（自动滞后 $L = \lfloor 4 (T / 100)^{2/9} \rfloor$，$T=10\text{k} \to 11, T=1\text{k} \to 6, T=504 \to 5$）：
     $$\eta = 1 + 2 \sum_{k=1}^{L} \left(1 - \frac{k}{L+1}\right) \hat{\rho}_k, \qquad \text{SR}_{\text{ann}}^{\text{HAC}} = \frac{\sqrt{252} \cdot \bar{d}}{\sqrt{\hat{\gamma}_0 \cdot \eta}}$$
   - 当 $T < 252$、$\hat{\gamma}_0 \le 10^{-18}$ 或 $\eta \le 10^{-12}$ 时返回 `null` 并写 `missing_reason = "lo_variance_degenerate"`。
   - OOS 校验 #1 使用 HAC 膨胀 Mertens 标准误 $\text{SE}_{\text{ann}} = \sqrt{252 / T} \cdot \sqrt{1 + (-\gamma_3 \text{SR}_d + \frac{\gamma_4 - 1}{4}\text{SR}_d^2) / \eta}$（根号内非正直接判 `fail` / `se_degenerate`）；策略本地 DSR 在 `strategy_validation.py` 中使用有效样本量 $T_{\text{eff}} = T / \eta$ 与血缘合并试次 `N` 计算（纯诊断，不改 `verify_core`）。
7. **3 折 Purged Walk-Forward、4 窗单危机剔除、参数高原与 6 窗逐轮危机解剖**：
   - 声明式固定参数单遍运行全历史状态机后在 Dev 计分窗切分 3 折，第 2/3 折头部剔除 `embargo = sp.effective_embargo_sessions(spec)` 交易日；要求 `>= 2/3` 折通过（`na` 不计通过），并标记 Dev→OOS 跨界持仓 `cross_boundary_holding`（诚实披露固定参数单遍切片仅度量分期稳定性）。
   - LOCO 复用 `verify_core.CRISIS_WINDOWS` 4 窗（剔除任一已覆盖窗并重算 $\bar{w}$ 后仍 `S > 0`）；`±20%` 参数高原仅重跑点指标（不嵌套零假设，遍历 `sp.perturbable_params`，要求全部非重复变体 `> 0` 且 `>= 0.50 × base`）。
   - 逐轮危机解剖表采用策略本地 6 窗常量（`DOTCOM_2000`、`GFC_2008`、`EURO_DEBT_2011: 2011-04-29..2011-10-03`、`QT_2018Q4: 2018-09-20..2018-12-24`、`COVID_2020`、`RATE_SHOCK_2022`），披露 Stage B MDD（A/B/策略）、`less_dd_pp`、`triggered`、`lead_lag_sessions`、`recovery_sessions`（未回本标 `censored`）、`<= 21d` 假信号次数与震荡磨损 `whipsaw_drag_pp`、10% ZigZag `n_bear_episodes` 及 `synthetic_tr` 标识。
8. **诚实封存 OOS 非矛盾检验（`2022-12-01+`）**：
   - 约 4 年（~1,000 交易日）样本无法独立确立高统计显著性，因此 OOS 定位为**非矛盾检验（Non-Contradiction Test）**，过关标签固定为 `evidence_grade = "dev_significant_oos_consistent"`（**永不标 `"validated"`**）。
   - 触发以下任一即判 `insufficient_oos`（任何到达 OOS 的 `promote_check` 均消耗 1 次血缘窥探预算）：
     - OOS 有效交易日 `< 504`；
     - OOS 期间 Schmitt 暴露切换 `< 4` 次；
     - `objective_enum == "drawdown"` 且 OOS 期间 **Benchmark A** 无 `>= 10%` 峰谷回调段。
   - 同时满足以下全部 4 项方判 `oos_pass`（否则 `fail_oos`）：
     1. `(SR_oos - SR_dev) / SE_ann >= -1.645`（Stage A 主动 HAC 夏普单侧 95% 非显著退化）；
     2. Stage B 年化净主动收益 `252 · mean(d^B_oos) >= -0.5%`；
     3. `MDD^B_strat <= 1.25 × MDD^B_benchB`；
     4. `turn_ann_oos <= 1.5 × turn_ann_dev`。
   - 服务端 `POST /api/strategies/trials` 在 `mode = "promote_check"` 下按 `(engine_version, protocol_version, spec_hash, data_fingerprint)` 键实施与 Events 同等级的**四重 `HTTP 409` 硬锁**（前置守卫先校验双链完好、从 `spec_json` 自派生引用事件 Dev+FDR 核验与 Fresh-Tail 锚点、同 `(hypothesis_family, protocol_version)` 至多允许 1 个 `promotable` 规格（`family_already_promoted`，镜像 Events 协议 v2.1 规则）、以及 `data_tier == "tradeable_etf"` 且 `survivorship_unverified == 0`，不通过则绝不触碰封存 OOS；G1 最新 explore 为 `pass_dev` 且多序列指纹匹配、G2 无终局裁决含已通过 OOS 行、G3 182 日固定复检步进、G4 血缘累计窥探 `< 3` 次），并在 `v3.3-p3` 同步让 `screens/events.py` 资格检查计入 `strategy_trials` 血缘窥探实现跨表双向闭环。诚实披露：`<= 3` 次预算与每族唯一晋升按服务端派生 `hypothesis_family`（`strategy:{objective_enum}:{sorted_roots}`）+ 引用事件血缘隔离计数；领域层 `strategy_validation.py` 按真实交易日轴精确推进 `j + 1 + embargo` 计算 Fresh-Tail 起点，而存储层 `verify_strategy_trial_chain` 独立校验不依赖 `daily_bars` 的保守周一至周五工作日下界 `_add_weekdays(last_peek_oos_end, embargo + 1)`（遇美股交易所节假日时账本复放纵深下界可比领域层真实交易日起点早 1–3 日，且允许多出节假日的报告 `oos_scored_start >= lineage_json.oos_scored_start`）。
9. **纯 Python 性能预算与批处理边界**：
   - 权益、最大回撤、Ulcer、零假设与自助法均用 C 级内建原语（`math.sumprod`、`map`、双倍前缀和）实现，绝不预先物化 `B` 份完整矩阵。
   - 性能基准门禁：合成 `N = 50, T = 10,000` 夹具单次完整试验 `<= 5 min`；每行账本记录 `python_version` 与 `perm_seed` 保证复现审计。

---

## 4. 数据

- **只读既有表**：`daily_bars`（拆股调整、不含分红原始 OHLCV，零改动）、`series_points`（`US3M`、`SPX_CAPE` 及事件目录序列）、`events`、`event_trials`。
- **Migration #19（`dividends` 与 `dividend_coverage`，v3.3-p1b）**：
  - `dividends`：`symbol TEXT NOT NULL`、`ex_date TEXT NOT NULL`、`cash_amount REAL NOT NULL CHECK (cash_amount > 0)`、`source TEXT NOT NULL`、`fetched_at TEXT NOT NULL`，`PRIMARY KEY (symbol, ex_date)`。
  - `dividend_coverage`：`symbol TEXT PRIMARY KEY`、`synced_from TEXT NOT NULL`、`synced_to TEXT NOT NULL`、`source TEXT NOT NULL`、`fetched_at TEXT NOT NULL`、`CHECK (synced_from <= synced_to)`，仅在有效 HTTP 200 响应解析后写入连续区间（404/429/空响应/隔离态绝不写入），用以严格区分「已同步但零分红」与「从未同步」。
  - 来源：Yahoo v8 `events=div,split`（与 `daily_bars` 同拆股基数）；Yahoo 日刷随 K 线零额外请求同步，`--source massive` 下经周刷与 `--dividends` 非阻塞同步；Yahoo 拆股自愈原子重刷，Massive 拆股自愈原子清空待重同步；配套 `^SP500TR` 离线交叉核验测试夹具。
- **Migration #20（`strategies` 与 `strategy_trials`，v3.3-p2b）**：
  - `strategies`：`id`、`key`、`version`、`spec_hash`、`status`（`draft` / `backtested` / `promoted` / `unpublished`）、`definition_json`、`latest_report_json`、`created_at`、`updated_at`，`UNIQUE(key, version)`、部分唯一索引 `idx_strategies_one_promoted_per_key`（每 `key` 至多 1 条 `promoted`）及 5 个 DB 级防篡改触发器（`trg_strategies_immutable_spec`、`trg_strategies_no_delete`、`trg_strategies_no_replace`、`trg_strategies_promote_requires_trial_insert`、`trg_strategies_promote_requires_trial_update`，禁止修改身份/定义、禁止 `DELETE`/`REPLACE`，且写入/升至 `promoted` 由 DB 触发器与存储层双重强校验匹配 `promotable` 行及 `definition_json ↔ spec_hash` 绑定）。
  - `strategy_trials`：只增不改试验账本，镜像 `event_trials` `typeof` 约束并增补 `engine_version`、`protocol_version`（表级钉死受支持封存协议 `strategy-proto-v1.0`）、`objective_enum`、`data_tier`、`survivorship_unverified`、`n_sessions_dev`、`n_sessions_oos`、`lineage_json`（锚定 `event_trials_watermark_id` + `event_trials_head_hash` 并由 `spec_json` 自派生引用事件与严格 `YYYY-MM-DD` Fresh-Tail 起点以支持确定性跨表复放）、`evidence_grade`、`python_version`、`prev_row_hash`、`row_hash`（含 `"table": "strategy_trials"` 域隔离），配表级 `CHECK` 约束（`oos_start = '2022-12-01'`、`oos_peek_count >= 0` 沿用累积血缘计数语义、`pass_dev`/`fail_dev`/`fail_fdr`/`fail_oos`/`insufficient_oos` 与阶段标记及 `p_value` 严格绑定，`verdict = 'promotable'` 强制 `oos_peek_count BETWEEN 1 AND 3`、`data_tier = 'tradeable_etf'`、`survivorship_unverified = 0` 且 `evidence_grade = 'dev_significant_oos_consistent'`；非 `promotable` 场景下的窥探上限与静态禁晋升守卫由 `evaluate_strategy_promote_eligibility` 与 `verify_strategy_trial_chain` 强制执行）与 4 个 SQLite 防篡改触发器（`trg_strategy_trials_no_update`、`trg_strategy_trials_no_delete`、`trg_strategy_trials_family_immutable`、`trg_strategy_trials_append_only_insert`），严禁改动既有 `event_trials` 表与触发器。

---

## 5. 接口与表

### 5.1 HTTP 与只读 `tb` CLI 入口

| 入口 | 性质 | 说明 |
| :--- | :---: | :--- |
| `GET /api/strategies` | 只读 | 列出策略版本、当前账本状态、晋升门控状态（`promote_eligible` / `promote_block_reason` / `promote_recheck_after`）与只读 `strategy_trials` 摘要 |
| `POST /api/strategies` | 写入 | 保存新策略草稿版本（修改参数生成新版本并自动摘下旧晋升状态） |
| `POST /api/strategies/trials` | 写入 | 服务端单事务 `BEGIN IMMEDIATE` 原子执行 `explore` / `promote_check` 并追加 `strategy_trials` 哈希链（忽略客户端伪造统计，实施四重 `409` 硬锁） |
| `GET /api/strategies/trials` | 只读 | 查询只增不改试验账本、`chain_valid` / `chain_errors` 哈希链与触发器校验结果及实时两级 FDR 汇总 |
| `POST /api/strategies/{id}/promote` / `unpublish` | 写入 | 仅当哈希链完好、上游引用事件未漂移、存在匹配 `spec_hash` 的 `promotable` 记录且同族无冲突时生效，否则 `HTTP 409` |
| `GET /api/strategies/{id}/signal?as_of=YYYY-MM-DD` | 只读 | 使用 `PRAGMA query_only = ON` 连接，由单一服务层构造器直接返回裸 `target_exposure/1` JSON（遵循 `dossier/1` 先例） |
| `tb strategy backtest --spec <file.json> [--as-of YYYY-MM-DD] [--format json\|md] [--db <path>]` | 严格只读 | 物理截断 `< 2022-12-01 - embargo` 的 Dev 描述性试算（`tb.strategy.backtest/1`，`stability: experimental`，绝不写库、不泄露 OOS） |
| `tb strategy signal --spec <id\|hash\|file> [--as-of YYYY-MM-DD] [--format json\|md] [--db <path>]` | 严格只读 | 标准 `tb.strategy.signal/1` 信封（`envelope_version = "1.0"`、`stability: experimental`），其 `data` 字段与 HTTP `GET /api/strategies/{id}/signal` 返回的 `target_exposure/1` **规范 JSON 逐字节一致**（数据缺失时 `complete = false` 且退出码仍为 `0`；仅规格/库/参数错返回非 `0`） |

### 5.2 跨平面只读契约：`target_exposure/1`

#### 负载示例（100% 合成代号）
```json
{
  "schema_version": "target_exposure/1",
  "producer": "tradingboard",
  "engine_version": "strategy-v1.0",
  "protocol_version": "strategy-proto-v1.0",
  "stability": "experimental",
  "strategy_id": "idx_riskoff_v1",
  "strategy_spec_hash": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "data_hash": "sha256:fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210",
  "return_basis": "total_return",
  "return_basis_enum": {"code": "total_return", "label": "全收益（含分红）"},
  "data_as_of": "2026-12-09",
  "signal_for_session": "2026-12-10",
  "signal_basis": "close",
  "fill_convention": "next_open",
  "stale": false,
  "complete": true,
  "actionable": true,
  "missing_reasons": [],
  "sleeve_exposure": 0.40,
  "prev_sleeve_exposure": 1.00,
  "legs": [
    {
      "symbol": "ETF_BROAD",
      "weight": 0.40,
      "prev_weight": 1.00,
      "state": {"code": "active_reduced", "label": "降档持仓"},
      "reason_codes": [
        {"code": "regime_ladder_step", "label": "状态阶梯降档"},
        {"code": "event_ref_active", "label": "上游事件窗生效"}
      ],
      "reference_stop": {
        "type": "atr_trail",
        "level_raw": 512.30,
        "hwm_raw": 541.85,
        "trigger_basis": "close",
        "price_basis_enum": {"code": "split_adj_div_unadj", "label": "拆股复权原始交易价（不含分红）"},
        "valid_for_session": "2026-12-10",
        "atr_value": 9.85,
        "atr_window": 14,
        "k_atr": 3.0
      }
    }
  ],
  "trial": {
    "trial_id": 42,
    "ledger_head_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "verdict_enum": {"code": "promotable", "label": "可晋升"},
    "oos_status_enum": {"code": "oos_pass", "label": "OOS 非矛盾通过"},
    "evidence_grade": "dev_significant_oos_consistent",
    "peeks_used": 1,
    "promoted": true,
    "promoted_at": "2026-12-09T12:00:00+00:00"
  },
  "cost_assumptions": {
    "commission_bps": 1.0,
    "spread_bps": 2.0,
    "slippage_bps": 3.0,
    "cash_yield": "US3M"
  }
}
```

#### Fail-Closed 硬安全不变量
1. **无操作指令、无账户字段**：严禁出现股数、美元金额、账户总资产、账户占比或 `BUY/SELL` 等交易指令词；
2. **多标的原生表达**：同时输出聚合 `sleeve_exposure` 与 `legs[]`，且当 `complete == true` 时恒满足 `sleeve_exposure == sum(leg.weight)`（误差 `<= 1e-9`）及 `0.0 <= sleeve_exposure <= 1.0`；
3. **缺失绝不伪装空仓**：`complete == false` 时，`sleeve_exposure` 必须为 **`null`（严禁为 `0.0`）**，`legs` 为 `[]`，`actionable` 为 `false`，`missing_reasons` 列出全部闭集 `{code, label}` 缺失原因；
4. **服务端统一裁决可行动位**：`actionable = complete and trial.promoted and (not stale)`，下游不必各自重写判定逻辑；
5. **契约一致性**：`tb strategy signal` 信封内 `data` 与 HTTP `GET /api/strategies/{id}/signal` 响应体规范 JSON 逐字节等价；
6. **目标权重与止损位语义唯一**：`prev_weight` 严格定义为上一交易日目标权重 `target[t-1]`（非隔夜漂移持仓），`state` 与 `reason_codes` 均为闭集 `EnumItem`；单腿 `reference_stop` 仅承载 `atr_trail`（含 `hwm_raw`、`atr_value`、`atr_window`、`trigger_basis: "close"` 与 `valid_for_session == signal_for_session`），绝不混入组合级 `fixed_dd_stop`。

#### `target_exposure/1` Draft 2020-12 JSON Schema 草案
```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:tradingboard:contract:target_exposure:v1",
  "title": "TradingBoard target_exposure/1",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "producer",
    "engine_version",
    "protocol_version",
    "stability",
    "strategy_id",
    "strategy_spec_hash",
    "data_hash",
    "return_basis",
    "return_basis_enum",
    "data_as_of",
    "signal_for_session",
    "signal_basis",
    "fill_convention",
    "stale",
    "complete",
    "actionable",
    "missing_reasons",
    "sleeve_exposure",
    "prev_sleeve_exposure",
    "legs",
    "trial",
    "cost_assumptions"
  ],
  "properties": {
    "schema_version": {"const": "target_exposure/1"},
    "producer": {"const": "tradingboard"},
    "engine_version": {"type": "string", "minLength": 1},
    "protocol_version": {"type": "string", "minLength": 1},
    "stability": {"enum": ["experimental", "stable"]},
    "strategy_id": {"type": "string", "minLength": 1},
    "strategy_spec_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
    "data_hash": {"type": ["string", "null"], "pattern": "^sha256:[0-9a-f]{64}$"},
    "return_basis": {"enum": ["total_return", "price_return_only"]},
    "return_basis_enum": {"$ref": "#/$defs/EnumItem"},
    "data_as_of": {"type": ["string", "null"], "format": "date"},
    "signal_for_session": {"type": ["string", "null"], "format": "date"},
    "signal_basis": {"const": "close"},
    "fill_convention": {"enum": ["next_open", "next_close"]},
    "stale": {"type": "boolean"},
    "complete": {"type": "boolean"},
    "actionable": {"type": "boolean"},
    "missing_reasons": {
      "type": "array",
      "items": {"$ref": "#/$defs/EnumItem"}
    },
    "sleeve_exposure": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
    "prev_sleeve_exposure": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
    "legs": {
      "type": "array",
      "maxItems": 50,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["symbol", "weight", "prev_weight", "state", "reason_codes", "reference_stop"],
        "properties": {
          "symbol": {"type": "string", "minLength": 1},
          "weight": {"type": "number", "minimum": 0.0, "maximum": 1.0},
          "prev_weight": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
          "state": {"$ref": "#/$defs/EnumItem"},
          "reason_codes": {"type": "array", "items": {"$ref": "#/$defs/EnumItem"}},
          "reference_stop": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "object",
                "additionalProperties": false,
                "required": [
                  "type",
                  "level_raw",
                  "hwm_raw",
                  "trigger_basis",
                  "price_basis_enum",
                  "valid_for_session",
                  "atr_value",
                  "atr_window",
                  "k_atr"
                ],
                "properties": {
                  "type": {"const": "atr_trail"},
                  "level_raw": {"type": "number", "exclusiveMinimum": 0.0},
                  "hwm_raw": {"type": "number", "exclusiveMinimum": 0.0},
                  "trigger_basis": {"const": "close"},
                  "price_basis_enum": {"$ref": "#/$defs/EnumItem"},
                  "valid_for_session": {"type": "string", "format": "date"},
                  "atr_value": {"type": "number", "exclusiveMinimum": 0.0},
                  "atr_window": {"type": "integer", "minimum": 2, "maximum": 2520},
                  "k_atr": {"type": "number", "exclusiveMinimum": 0.0}
                }
              }
            ]
          }
        }
      }
    },
    "trial": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "trial_id",
            "ledger_head_hash",
            "verdict_enum",
            "oos_status_enum",
            "evidence_grade",
            "peeks_used",
            "promoted",
            "promoted_at"
          ],
          "properties": {
            "trial_id": {"type": "integer", "minimum": 1},
            "ledger_head_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
            "verdict_enum": {"$ref": "#/$defs/EnumItem"},
            "oos_status_enum": {"$ref": "#/$defs/EnumItem"},
            "evidence_grade": {"type": ["string", "null"]},
            "peeks_used": {"type": "integer", "minimum": 0, "maximum": 3},
            "promoted": {"type": "boolean"},
            "promoted_at": {"type": ["string", "null"]}
          }
        }
      ]
    },
    "cost_assumptions": {
      "type": "object",
      "additionalProperties": false,
      "required": ["commission_bps", "spread_bps", "slippage_bps", "cash_yield"],
      "properties": {
        "commission_bps": {"type": "number", "minimum": 0.0},
        "spread_bps": {"type": "number", "minimum": 0.0},
        "slippage_bps": {"type": "number", "minimum": 0.0},
        "cash_yield": {"enum": ["US3M", "none"]}
      }
    }
  },
  "$defs": {
    "EnumItem": {
      "type": "object",
      "additionalProperties": false,
      "required": ["code", "label"],
      "properties": {
        "code": {"type": "string", "pattern": "^[a-z0-9_]+$"},
        "label": {"type": "string", "minLength": 1}
      }
    }
  },
  "allOf": [
    {
      "if": {"properties": {"complete": {"const": false}}, "required": ["complete"]},
      "then": {
        "properties": {
          "sleeve_exposure": {"type": "null"},
          "actionable": {"const": false},
          "legs": {"maxItems": 0},
          "missing_reasons": {"minItems": 1}
        }
      }
    },
    {
      "if": {"properties": {"complete": {"const": true}}, "required": ["complete"]},
      "then": {
        "properties": {
          "sleeve_exposure": {"type": "number", "minimum": 0.0, "maximum": 1.0},
          "missing_reasons": {"maxItems": 0}
        }
      }
    }
  ]
}
```

---

## 6. 完成标准

- **`v3.3-p0`（PRD & 模块设计对齐）**：人工明确审批 `docs/PRD.md`、`docs/GOVERNANCE.md` 与本文档范围、5 项统计/会计红线及 8 切片排期；`make check` 全绿。
- **`v3.3-p1a`（`verify_core` 纯重构）**：`events_validation.py` 抽离 `verify_core.py` 后，Events 全部单测与合成夹具下 `event_trials` 哈希链/裁决**逐字节一致**。
- **`v3.3-p1b`（Migration #19 `dividends` + 两段式全收益）**：Yahoo `events=div` 采集与拆股联动重刷单测通过；`^SP500TR` 交叉校验在费率 + 20 bp/年内；全局禁用 `adjclose` 单测生效；隔夜旧权重、除息调高水位与 `US3M` Act/365（`<= 5d` 债市假期宽限 / `> 5d` fail-closed）边界单测全绿。
- **`v3.3-p2a`（策略规格、原语与单引擎）**：9 个封闭原语 10× 未来篡改逐字节一致；Stage A/B 共享完全相同 `w_t`（含 `fixed_dd_stop` 不读 Stage B 验证）；Reality Gap 瀑布精确求和；零 `numpy`、零 I/O、`BARE_IF_LIMIT = 0`。
- **`v3.3-p2b`（验证协议 v1 + Migration #20 账本）**：分窗 Benchmark B、环形平移 + 条件 Spell-Shuffle + 抄底 `deployment_relocation`、`max(p_applicable)` 两级 FDR、Bartlett 核 Lo(2002)、`event_ref` 血缘合并试次与新鲜尾 OOS、非矛盾 OOS、4 触发器防篡改单测与 `N = 50, T = 10,000 <= 5 min` 性能基准全部通过。
- **`v3.3-p3`（API + `tb` CLI + `target_exposure/1` 契约）**：四重 409 硬锁、客户端伪造统计忽略、`canonical_json(cli.data) == canonical_json(http_body)`、`complete=false → sleeve_exposure=null, actionable=false` 及 `openapi.json` / `schema.d.ts` / `CONTRACT_CHANGELOG.md` 零漂移通过。
- **`v3.3-p4a` & `v3.3-p4b`（React UI 与 `verify-tradingboard`）**：`/events?view=strategies` 浏览器零报错端到端验收；`verify-tradingboard` 同步更新并通过孤立合成库全量实测与异构盲审。

---

## 7. 待定

- `target_exposure/1` 契约稳定性升级：v3.3 初期以 `stability: "experimental"` 发布，待 `v3.3-p3` 联调与下游只读回归稳定后再评估升格 `stable` 并锁定黄金 Fixture。
- 未来扩展点时成分表：若后续版本引入点时历史成分股清单（规避当前名单幸存者偏差），再评估放开单股 `N ≤ 50` 池的 `promotable` 晋升通道。
- `v3.3-p4b` 后评估是否将工作台 3 标题微调为「研究台」（当前为保护既有 `verify-tradingboard` 路由与场景基线，保持 `/events` 与热键 `3` 不变）。

---

## 8. 增补：`strategy/2`（`engine_version = "strategy-v2.0"`，100% 向后兼容冻结 `strategy/1`）

在不修改既有 `strategy-proto-v1.0` 账本协议、不改动数据库表结构、且保持全部 `strategy/1` 规格 `semantic_spec_dict` 与 SHA-256 `spec_hash` 逐字节冻结不变的前提下，新增 `schema_version = "strategy/2"`（引擎版本 `engine_version = "strategy-v2.0"`）：

1. **严格因果再平衡频率（`execution.rebalance_cadence ∈ {"daily", "weekly", "monthly"}`，默认 `"daily"`）**：
   - 严禁前视 `dates[k + 1]`：`"daily"` 每交易日再平衡；`"weekly"` 仅在 `k == 0` 或 `dates[k]` 与 `dates[k - 1]` ISO `(year, week)` 变化时再平衡；`"monthly"` 仅在 `k == 0` 或 `dates[k][:7] != dates[k - 1][:7]` 时再平衡。
   - **非再平衡日保护性止损优先**：非再平衡日仍立即执行 `atr_trail` / `fixed_dd_stop`（触发或冷却中标的立即归零），其余未止损标的维持 `prev_targets` 并发出原因码 `rebalance_cadence_hold`。
2. **因果再平衡死区（`execution.rebalance_band`，`0.01` 粗粒度格 `[0.00, 0.25]`，默认 `0.0`）**：
   - 在已排期再平衡日（`k > 0`）、当日无止损触发、且非零持仓标的集合未变化时，若目标权重 L1 变动 `sum_i |w_masked[i] - prev_targets[i]|` 严格小于 `rebalance_band`（且 `> 0`），维持 `prev_targets` 并发出原因码 `rebalance_band_hold`。
   - 当 `rebalance_band > 0.0` 时纳入 `±20%` 参数高原扰动（按 `0.01` 格截断至 `[0.01, 0.25]`，与基准重合则去重）。
3. **纯 stdlib Ledoit–Wolf 协方差波动率定容（`sizing.mode = "cov_vol_target"`）**：
   - 参数要求 `vol_window ∈ [20, 2520]`、`target_vol_pct ∈ [2, 60]`、`max_single_weight ∈ [0.05, 1.00]`（`0.05` 格），禁用 `atr_window` / `k_atr` / `risk_budget_pct`。
   - 在 `domain/strategy_engine.py` 内以 100% 纯 Python stdlib 实现 Ledoit–Wolf (2004b) 等相关系数收缩日频协方差 `_ledoit_wolf_const_corr_cov`（与 `quant_math.compute_ledoit_wolf_cov(..., target="constant_corr")` 数值一致 `<= 1e-10`，优雅处理 `N == 1`、零方差及 `T < 2`），仅消费 `[idx - vol_window + 1 .. idx]` 因果对数收益，以逆波基权 `b_i = sleeve_exposure * (1/v_i) / sum(1/v_j)` 核算组合年化波动率并缩放 `min(1.0, target_vol_pct / port_vol_ann_pct)`，随后复用统一单标的上限截断与总暴露约束。
4. **冻结 `strategy/1` 隔离**：`schema_version == "strategy/1"` 显式拒绝 `sizing.mode == "cov_vol_target"` 及 `execution` 中出现 `rebalance_cadence` / `rebalance_band` 键（`StrategySpecError` / HTTP `422`）。

---

## 9. 增补：`strategy-proto-v1.1` 门禁校准与向后兼容账本 Migration #23（v5-b3）

在不削弱任何统计刚性不变量（Stage A/B 线性摩擦与 `m* >= 2.0×`、分窗暴露匹配 Benchmark B、Besag–Clifford 三类匹配零假设、两级 Simes + BH FDR `q <= 0.10`、4 触发器不可篡改哈希链、`>= 2022-12-01` Fresh-Tail `<= 3` 次封存 OOS、零未来函数与冻结 `strategy/1` 引擎语义）的前提下，升级活动协议至 `STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.1"` 并提供原子向后兼容迁移：

1. **Migration #23 与跨版本账本共存（`db.py` / `store.py`）**：
   - 在原子 `BEGIN ... COMMIT` 事务内重建 `strategy_trials`，100% 逐字节保留全部既有 `strategy-proto-v1.0` 历史行及 `id`/`prev_row_hash`/`row_hash`，放开 `protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')` 并在 4 个防篡改触发器及 `strategies` 晋升触发器中保持完整防篡改门控（`family_immutable` 与 `is_first_for_hash = 1` 唯一性按 `protocol_version` 隔离，OOS 窥探预算跨版本累计不重置）。
   - `verify_strategy_trial_chain` 同时核验历史 `v1.0`（沿用 v1.0 禁运期公式复放）与活动 `v1.1` 行；新试验与实时 FDR 默认写入/归桶于 `strategy-proto-v1.1`，避免历史 `v1.0` 试验污染新协议 FDR 桶。
2. **G1 · 后向预热（`warmup_sessions`）与前向禁运（`embargo_sessions`）解耦**：
   - `warmup_sessions = max_lookback_sessions(spec)` 仅作用于计分窗口起点 `t0`；因果前向禁运收敛为 `effective_embargo_sessions(spec) = max(21, max_event_hold_sessions, hysteresis_span_sessions, cadence_sessions)`，消除 `SMA(200)` / `TSMOM(126)` / `pct_lookback=1260` 误删 `RATE_SHOCK_2022` 与多年 Dev 样本，同时严格截断在 `oos_start - embargo_sessions`。
3. **G2 · `drawdown` 目标熊市折严格 Pareto 支配**：
   - 3 折 Purged WF 中当基准 `CAGR_B <= 0`（如 2000 科网崩盘期）时，不再将 `Martin Ratio = None` 按 `na` 误判失败，改为检验严格 Pareto 支配（Stage A & Stage B 均满足 `CAGR_strat > CAGR_B` 且 `Ulcer_strat < Ulcer_B` 则判 `pass` 并记 `fold_note = "bear_pareto_dominance"`，否则判 `fail`）。
4. **G3 · 公共计分窗口分布级参数高原与 `pct_threshold` 扰动**：
   - 纳入 `realized_vol.pct_threshold`（0.05 离散格 `±20%` 截断至 `[0.05, 0.95]`）；基准与全部 `±20%` 变体对齐至同一公共计分起点 `[t0_common .. dev_end]`；采用分布级稳健门禁（`median_retention >= 0.60` ∧ `pass_fraction_40 >= 0.75` ∧ `worst_retention >= -0.10`，且 `len(variants) <= 2` 时强制全部变体 `>= 0.50`）。
5. **G4 · 跨缺口安全分段 LOCO HAC 与危机保险纪律**：
   - 剔除危机窗口后按连续片段 `[seg_before, seg_after]` 分别计算段内 Bartlett HAC 滞后自协方差与分段 Ulcer，绝不跨缺口配对或泄漏高水位。
   - `drawdown` 目标在 LOCO 中评估非危机段无退化纪律（`cagr_giveup_rem_pp <= 1.50` ∧ `ulcer_strat_rem <= 1.05 × ulcer_b_rem`）并要求在 Crisis Anatomy 中至少 2 轮不同历史危机实现最大回撤下降（`delta_mdd > 0`，杜绝单次危机巧合）；`risk_adjusted` / `dip_buy` 维持严格正残余主指标（含分段安全 HAC）。
6. **G5 · 多资产轮动活跃度与满仓带宽（`N >= 2`）**：
   - 单标的择时（`N == 1`）严格保留 `e_bar ∈ [0.10, 0.95]` 与标量 Schmitt 切换；多资产组合（`N >= 2`）放宽至 `e_bar ∈ [0.10, 1.00]`，允许以 L1 权重分散度（`mean(||w_t - w_bar||_1) >= 0.15`）且实质调仓次数（`||w_t - w_{t-1}||_1 >= 0.10` 在 Dev `>= 10` / OOS `>= 4`）证明真实主动轮动（静态买入持有恒为 `0` 仍被拒绝）。

---

## 10. 增补：`strategy-proto-v1.2` 风控数学与最坏情景回撤底线硬门控（v5-d2）

在 100% 冻结历史 `strategy-proto-v1.0` 与 `strategy-proto-v1.1` 账本哈希链、保持未声明 `risk_limits` 的全部 `strategy/1` & `strategy/2` 规格 `semantic_spec_dict` 与 SHA-256 `spec_hash` 逐字节不变、且不改变任何 `openapi.json` 路由契约的前提下，升级活动协议至 `STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.2"`，将 Dev 端风控数学与最坏情景回撤底线硬接入 OOS 揭封前门控：

1. **Migration #24 与跨版本账本共存（`db.py` / `store.py`）**：
   - 在原子 `BEGIN ... COMMIT` 事务内重建 `strategy_trials`（`strategy_trials_v24`），100% 逐字节保留全部既有 `strategy-proto-v1.0` 与 `strategy-proto-v1.1` 历史行及 `id`/`prev_row_hash`/`row_hash`/`sqlite_sequence`，扩展 `protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2')` 并完整保留 4 个防篡改触发器与 `strategies` 晋升触发器。
   - `v1.2` 实时 FDR 桶按 `protocol_version` 隔离（不与历史 `v1.0`/`v1.1` 混桶）；血缘 OOS 窥探预算（`<= 3`）继续跨协议累计不重置。
2. **策略可声明的最坏可承受回撤底线（`risk_limits.max_tolerable_dd_pct`）**：
   - `strategy/1` 与 `strategy/2` 均允许附带可选块 `risk_limits.max_tolerable_dd_pct`（实数比例 `(0.05, 0.80]`，如 `0.25` 表示 25% 最大回撤红线；省略时采用协议默认安全红线 `DEFAULT_MAX_TOLERABLE_DD_FRAC = 0.25`）。
   - 向后兼容哈希不变量：未显式声明 `risk_limits`（或 `max_tolerable_dd_pct = null`）时，`semantic_spec_dict` 不包含 `risk_limits` 键，历史规格 `spec_hash()` 保持 100% 逐字节一致。
3. **纯 stdlib Dev 风控数学评估（`domain/strategy_validation.py`，零 I/O、零 numpy/scipy）**：
   - **Dev `MinTRL`（`compute_dev_min_trl`）**：使用 Bailey–López de Prado + Lo(2002) Bartlett HAC 闭式公式计算 95% 置信度所需最小观测期 `min_trl_sessions` 及 `min_trl_passed`（`risk_adjusted` / `dip_buy` 评估 Stage B 净超额收益 `d_b_dev`；`drawdown` 评估 Stage B 相对现金超额收益 `r_b_dev - c_on`）。
   - **Dev 因果四态波动率分层防塌陷（`evaluate_dev_vol_regime_summary`）**：严格滞后 `<= t - 1`、物理截断 `<= dev_scored_end`，优先采用 `vix_hybrid`（不足时回退 21 日因果 EWMA 实现波动率滚动分位 `asset_rv_percentile`），检测四个波动状态（`low_vol` / `normal_vol` / `high_vol` / `crisis`）中是否存在任一覆盖状态（`>= 63` 交易日）发生灾难性塌陷（`active_cagr_pp < -15.0` 且 Bartlett HAC 夏普 `< -0.50`），并将 `regime_collapse_detected`、`worst_vol_regime_key`、`worst_vol_regime_active_cagr_pp` 持久化至 `report_json`。
4. **OOS 揭封前硬风控门控 G5（`evaluate_dev_risk_hard_gate` → `store.evaluate_strategy_promote_eligibility`）**：
   - 在 G1–G4 通过后、**揭封 OOS 之前**，依次校验 4 项硬底线，任一不通过即返回 HTTP `409` / CLI 退出码 `12`，**消耗 0 次 OOS 窥探额度**：
     - `dev_min_trl_failed`：`min_trl_passed` 非 `True`（Dev 有效观测期短于 95% 置信度所需 MinTRL）。
     - `dev_regime_collapse`：因果四态波动率分层检测到单一覆盖状态塌陷。
     - `dev_mc_incomplete`：`simulation_runs` 中匹配当前 `spec_hash` 与 Dev 数据指纹的有效 `split='dev_only'` 记录未完整覆盖全部 3 项必需压力测试：`block_bootstrap`、`timing_jitter`（严格排除 `joint_param_perturbation`）、以及 `regime_stress (scenario_id='crisis_2x_overweight')`（严格剔除 `full_unsealed` 与无效记录）。
     - `dev_worst_dd_exceeded`：上述 3 项必需 Dev 蒙特卡洛模拟中任一项的 P95 最大回撤（`max_drawdown_pct.p95 / 100.0`）超过 `max_tolerable_dd_pct` 底线。

---

## 11. 增补：`strategy/3`（`engine_version = "strategy-v3.0"`，3 项低自由度实务原语与 `examples/strategies/` 经典模板包 · v5-d3）

在不改动数据库表结构、保持 `strategy-proto-v1.2` 账本与全部既有 `strategy/1` & `strategy/2` 规格 `semantic_spec_dict`、`spec_hash()` 及 `MarketDataBundle.compute_data_hash()` **100% 逐字节冻结不变**的前提下，新增 `schema_version = "strategy/3"`（引擎版本 `engine_version = "strategy-v3.0"`），继承全部 `strategy/2` 能力（`cov_vol_target`、`rebalance_cadence`、`rebalance_band`、`hold_drifted` 零幽灵换手及 `risk_limits.max_tolerable_dd_pct`），并补齐 3 项最小高价值实务原语：

1. **原语 A · 显式避险槽（`execution.defensive_asset: str | None = None`）**：
   - 仅限 `strategy/3`（`strategy/1` 与 `strategy/2` 显式拒绝并报错 `requires schema_version='strategy/3'`）；必须为合法大写标的代码、禁止与 `universe.symbols` 重叠且禁止命中 `events.is_series_ineligible(...)`。
   - 纳入 `referenced_symbols(spec)`、`resolve_universe_tiers_and_survivorship` 与 `StrategyBacktestResult.symbol_data_tiers`：强制校验日线对齐、真实开盘价（`next_open`）、全区间分红覆盖（`total_return`）及可交易 ETF 层级（非 ETF 标的一律降级为 `untradeable_index` 或标记 `survivorship_unverified` 阻断晋升）。
   - **单引擎真实摩擦核算**：风险腿总暴露为 `sleeve_exposure = sum(w_risky) <= 1.0`，避险槽承接余量 `w_def = max(0.0, 1.0 - sleeve_exposure)` 并连同风险腿一并送入 `total_return.advance_session`，使风险资产与避险资产切换在 Stage A/B 中承担真实双边换手摩擦、除息与隔夜漂移；非再平衡日 / 死区保持且未触发止损时，`hold_drifted = True` 同时自然漂移风险腿与避险槽（零幽灵换手）；若单腿 ATR 或组合 DD 止损中途触发，释放权重立即切入避险槽并置 `hold_drifted = False`。
   - **`target_exposure/1` 与验证不变量**：`legs` 与 `sleeve_exposure` 严格保持风险资产口径；新增可选 `defensive_allocation: {symbol, weight, prev_weight} | null`（当 `complete=True` 且配置 `defensive_asset` 时恒满足 `|sleeve_exposure + defensive_allocation.weight - 1.0| <= 1e-9`；缺失或未配置时为 `null`）。验证层 `Benchmark B` 使用精确暴露与避险槽匹配的静态均值组合 `(w_bar_0, ..., w_bar_{N-1}, 1 - e_bar)`，`Benchmark A` 保持 100% 归一化风险标的；环形平移、Spell-Shuffle 与 `dip_buy` 投放重排零假设成对携带风险与避险权重，而活跃度/Schmitt 门禁始终度量风险暴露 `sleeve_exposure`。
2. **原语 B · 因果排名退出缓冲（`selection.exit_rank_buffer: int | None = None`）**：
   - 仅限 `strategy/3` 且必须配合 `selection.top_k` 使用，合法整数范围 `[1, 20]`；纳入 `perturbable_params` 与 `±20%` 参数高原扰动。
   - 严格因果状态化排名：在所有通过 `filter_signal` 的合格标的中按 `(-rel_strength, symbol)` 升序排 1-based 名次；优先保留上期在仓且排名 `<= top_k + exit_rank_buffer` 的老持仓（按名次最多保留 `top_k` 只），剩余名额由排名最高的非持仓合格标的补齐；因缓冲区得以保留（名次落于 `(top_k, top_k + exit_rank_buffer]`）的腿发出闭集原因码 `selection_buffer_retained`。
3. **原语 C · 因果宏观序列直连原语（`series_level` / `series_percentile`）**：
   - 仅限 `strategy/3`，可用于 `regime`（`signal` / `votes`）与 `selection.filter_signal`；`series_level` 支持带符号有限阈值 `[-10000.0, 10000.0]`（至多 6 位小数，支持 `CURVE_2Y < 0.0`、`REAL10Y` 等负值指标），`series_percentile` 在严格因果滚动窗口 `[t - pct_lookback + 1 .. t]`（`pct_lookback ∈ [20, 2520]`，`pct_threshold ∈ [0.05, 0.95]` 步长 `0.05`）上计算对称中位分位（任一缺失或非有限值即传播 `None`）。
   - **Fail-Closed 资格准入与严格 `AvailRule`**：解析期拒绝所有 `events.is_series_ineligible(...)` 序列（`SOFR`、`IORB`、`IOER`、`RPONTSYD`、`RRPONTSYD`、`WRESBAL`、`WALCL`、`WDTGAL`、`NFCI`、`ANFCI`、`NFCILEVERAGE`、`COT_*`），并限定于显式闭集因果宏观白名单（`VIX`、`BAA10Y`、`HY_OAS`、`SPX_CAPE`、`CURVE_2Y` 等 34 条公开序列）；宏观键独立归口 `referenced_macro_series(spec)`（绝不进入 `referenced_symbols` 触发分红覆盖校验）、按显式保守 `AvailRule`（FRED/CBOE/曲线 `t1`、`SPX_CAPE` `monthly_next_15th`、同日行情收盘 `t0`）与 `MAX_LAG_DAYS` 因果对齐截断，缺失或过期时 fail-closed 返回 `missing_macro_series`，假设族根记为 `macro:<key>`。
4. **`examples/strategies/` 5+1 经典公开模板包（永不自动入库）**：
   - 在仓库 `examples/strategies/` 下提供 6 份零私人参数、纯公开 ETF / 宏观序列的 `strategy/3` 研究模板（Faber SMA200、Carver EWMAC Cov-Vol、AHL Donchian Breakout CTA、AQR TSMOM Vol-Managed、Antonacci Dual Momentum Sector Rotation 与三因子 Macro Risk Guard Composition）及使用说明 `examples/strategies/README.md`，仅供用户按需通过 `tb strategies backtest` / `tb strategy backtest` 只读试算或显式建稿，**绝不随数据库初始化自动写入 `strategies` 表**。

---

## 12. 增补：`strategy-proto-v1.5`（`drawdown` `MinTRL` 现金超额修复、`v1.4` 只读冻结与 `v1.4 + v1.5` 合池 FDR / 谱系核算 · Migration #34）

在不改动 `crisis_consistency` 数学公式与阈值、不修改历史 `strategy-proto-v1.0..v1.4` 已落库哈希链行、且保持 `STRATEGY_PROTOCOL_VERSION = "strategy-proto-v1.2"` 与既有 `v1.2` / `v1.3` 默认写路径冻结不变的前提下，引入 `STRATEGY_PROTOCOL_VERSION_V1_5 = "strategy-proto-v1.5"` 并将 `strategy-proto-v1.4` 移出 `ACTIVE_WRITE_PROTOCOL_VERSIONS`（保留于 `SUPPORTED_STRATEGY_PROTOCOL_VERSIONS` 只读验证与回放）：

1. **Migration #34（`user_version = 34`）与 `v1.4` 只读冻结（`db.py` / `schema_latest.sql` / `strategy_spec.py`）**：
   - 原子重建 `strategy_trials`（`strategy_trials_v34`），100% 逐字节保留全部 `v1.0..v1.4` 历史行、`id`、`sqlite_sequence` 与哈希链，在表级 `CHECK` 约束与全部 4+2 防篡改/晋升触发器中扩展放行 `'strategy-proto-v1.5'`。
   - 应用层将 `strategy-proto-v1.4` 移出 `ACTIVE_WRITE_PROTOCOL_VERSIONS`（`POST /api/strategies/trials`、`compute_strategy_lineage_snapshot`、`evaluate_strategy_promote_eligibility` 及 `tb strategies qualify --protocol-version` 均拒绝以 `v1.4` 发起新写入），历史 `v1.4` 行继续可只读查询并通过 `verify_strategy_trial_chain` 全量复放。
2. **单一数学修复：`drawdown` `MinTRL` 恢复现金超额序列（`_sv_oos.py`）**：
   - 原因：`drawdown` 目标主统计量为 `MR(strat) - MR(B)` 且协议允许最多 `1.0 pp/yr` 相对暴露匹配基准 B 的 CAGR 让渡；但 `v1.4` 将 `drawdown` 的 Dev `MinTRL` 改为跑在主动超额 `d_b_dev = r_b_dev - r_b_bench_b`（`SR* = 0`）上，由于算术均值 `≈ CAGR + σ²/2`，低波防御型策略在同等 CAGR 下天然有 `mean(d) < 0`，从而在数学上反转为要求显著跑赢基准 B。
   - 修复：`v1.5` 对 `objective_enum == "drawdown"` 恢复 `min_trl_series = r_b_dev - c_on`（相对无风险现金超额，与 §10 文档一致）；`v1.4` 保持 `d_b_dev` 以确保历史行复现不漂移；`risk_adjusted` 与 `dip_buy` 在所有协议版本均继续使用 `d_b_dev`。`crisis_consistency`、`inconclusive_underpowered` 与 `untradeable_index` Dev-only 校验均对 `v1.4` 与 `v1.5` 一致生效。
3. **`v1.4 + v1.5` 规范桶家族与 FDR / 谱系合池防洗刷（`_sv_stats.py` / `store.py` / `_strategies_routes.py`）**：
   - `v1.4` 与 `v1.5` 映射至同一粗粒度资产桶假设族 `strategy:v14:{objective}:{'+'.join(sorted(buckets))}`。
   - 两级 Simes + BH + BB FDR（`list_strategy_fdr_registered_trials`、`verify_strategy_trial_chain` 复放）、同族唯一晋升锁（`get_promoted_strategy_spec_in_family`、`evaluate_strategy_promote_eligibility`、`promote_strategy_endpoint`）、经验夏普方差统计及 `strat_fam_hashes` / `n_trials_lineage` 均将 `v1.4 + v1.5` 合池计数，杜绝通过协议升级重置 `M` 或清洗试次。
   - **更严格的 `v1.5` 谱系试次核算**：`v1.5` 在 `n_trials_lineage` 中同时计入全局 `factor_screen` 与按 `hypothesis_family` 过滤的 `stage1_perf_rejected` 筛选审计计数（`stage1_rejected_trials`），并由 `verify_strategy_trial_chain` 确定性复放核验。
4. **CLI Stage-1 协议回显与家族一致性修复（`cli/qualify.py`）**：
   - 将显式传入的 `--protocol-version`（如 `strategy-proto-v1.5`）完整透传至 `_fast_screen_metrics_to_bt_data`、Stage-1 `hypothesis_family` 派生、`screening_audit` 写入、单规格 `base_data["protocol_version"]` 与 `--batch` 汇总负载，避免 Stage-1 误回显 `v1.2`/`v1.3` 或将淘汰审计记入旧家族名。
