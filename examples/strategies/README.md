# TradingBoard Classic Public Strategy Starter Templates (`strategy/3`)

> **纯公开研究教育模板声明**：本目录收录 5+1 套经典公开文献低自由度量化验证模板（`schema_version = "strategy/3"`），**永不自动灌入数据库（never auto-seeded）**，不包含任何个人持仓、私人参数或交易指令。全部标的均为公开长历史美股 ETF 与公开宏观序列。

## 模板清单

| 文件 | 经典原型 | 核心 `strategy/3` 原语 | 风险标的池 | 避险槽 | 主目标 |
| :--- | :--- | :--- | :--- | :---: | :---: |
| `01_faber_spy_sma200_defense.json` | Meb Faber (2007) SMA200 月频防御 | `defensive_asset` + `monthly` + `risk_limits` | `SPY` | `SHY` | `drawdown` |
| `02_carver_ewmac_cross_asset_cov_vol.json` | Rob Carver EWMAC(16,64) 跨资产趋势 | `cov_vol_target` + `weekly` + `rebalance_band=0.05` + `defensive_asset` | `DBC, EFA, GLD, IEF, SPY, TLT` | `SHY` | `risk_adjusted` |
| `03_ahl_donchian_breakout_cta.json` | AHL 唐奇安通道突破(55/20) CTA | `donchian_breakout` + `inv_vol` + `atr_trail` + `cooldown_days=5` + `defensive_asset` | `DBC, GLD, QQQ, SPY, TLT` | `SHY` | `risk_adjusted` |
| `04_aqr_tsmom_vol_managed.json` | AQR TSMOM(12-1) 波动率管理 | `tsmom(252, skip=21)` + `vol_target` + `monthly` + `defensive_asset` | `EFA, GLD, IWM, QQQ, SPY, TLT` | `SHY` | `risk_adjusted` |
| `05_antonacci_dual_momentum_sector_rotation.json` | Antonacci 双动量行业轮动 | `top_k=3` + **`exit_rank_buffer=2`** + `monthly` + `defensive_asset` | 9 只 1998 SPDR 行业 ETF | `IEF` | `risk_adjusted` |
| `06_macro_risk_guard_composition.json` | 三因子正交宏观风控组合 | `vote_ladder` + **`series_level(BAA10Y)`** (`t1`) + **`series_percentile(VIX)`** + `defensive_asset` | `SPY` | `SHY` | `drawdown` |

## 使用方式（只读 Dev 预筛 / 单命令两阶段资格核验）

1. **Stage 1 无状态只读 Dev 预筛（零写库、零 FDR 污染，强制物理截断于 OOS 封存日 `2022-12-01` 之前）**：

```bash
# 单命令两阶段预筛（不加 --commit => 零账本写入，零 OOS 访问）
uv run --project backend tb strategies qualify \
  --spec examples/strategies/02_carver_ewmac_cross_asset_cov_vol.json \
  --api http://127.0.0.1:4200 --format md

# 或直连只读 SQLite 运行描述性回测
uv run --project backend tb strategy backtest \
  --spec examples/strategies/06_macro_risk_guard_composition.json \
  --db data/tradingboard.sqlite
```

2. **Stage 2 预算受限完整 D2 + 3×Dev MC 资格核验（仅 `TB_AGENT_TOKEN`，零 OOS 访问）**：

```bash
TB_AGENT_TOKEN="$TB_AGENT_TOKEN" uv run --project backend tb strategies qualify \
  --spec examples/strategies/02_carver_ewmac_cross_asset_cov_vol.json \
  --commit --max-daily-trials 5 \
  --api http://127.0.0.1:4200 --format md
```

> 提示：所有模板均声明 `return_basis = "total_return"` 与 `fill_convention = "next_open"`，运行前请确保数据库已同步对应 ETF 的日线行情与分红覆盖（`dividend_coverage`），以及 `US3M`、`BAA10Y`、`VIX` 等公开宏观序列。

---

## 可复现 Dev 实测基准记录（`strategy-proto-v1.3` · 严格 Dev `< 2022-12-01` · 零 OOS 访问）

本目录提供只读基准复现脚本 [`run_dev_benchmarks.py`](./run_dev_benchmarks.py)（严格只读打开 SQLite `mode=ro`，绝不写库、绝不修改模板文件、绝不触碰 OOS 日期），使用 Wave 3 向量化 NumPy 引擎（`strategy-proto-v1.3`）对全部 6 套模板执行 Stage 1 描述性回测与完整 Dev `explore` 验证（含匹配零假设置换、参数高原、MinTRL 与因果四态波动分层）。

### 1. 确定性 15 年多状态合成市场基准（`--synthetic`，Seed `20261216`，`total_return`）

涵盖 2007–2022 多状态合成行情（含 2008 式熊市、2011 震荡、2018Q4 急跌、2020 式流动性冲击、2022 式股债双杀加息周期、季度合成现金分红、`US3M`、`BAA10Y` 与 `VIX`）：

| Template | Basis | Dev Span (N) | CAGR(B) | Bench B | HAC SR | MaxDD | `e_bar` | Turn | MinTRL | `p_fam` | Verdict | S1 (ms) | Explore v1.3 (ms) |
|---|---|---|---:|---:|---:|---:|---:|---:|:---:|---:|---|---:|---:|
| `01_faber_spy_sma200_defense.json` | `total_return` | `2007-10-10..2022-11-01` (3930) | 7.80% | 1.09% | 0.53 | 28.74% | 0.67 | 3.08x | PASS | 0.1310 | `fail_dev` | 345.9 | 558.8 |
| `02_carver_ewmac_cross_asset_cov_vol.json` | `total_return` | `2007-06-29..2022-11-01` (4003) | 7.12% | 2.81% | 0.63 | 18.62% | 0.76 | 11.67x | PASS | 0.0199 | `pass_dev` | 729.1 | 1283.2 |
| `03_ahl_donchian_breakout_cta.json` | `total_return` | `2007-03-29..2022-11-01` (4069) | 8.01% | 3.17% | 0.62 | 14.84% | 0.53 | 23.47x | PASS | 0.0028 | `pass_dev` | 637.8 | 1895.0 |
| `04_aqr_tsmom_vol_managed.json` | `total_return` | `2007-12-24..2022-11-01` (3877) | 6.15% | 2.50% | 0.50 | 29.72% | 0.56 | 2.72x | PASS | 0.0859 | `pass_dev` | 663.2 | 898.0 |
| `05_antonacci_dual_momentum_sector_rotation.json` | `total_return` | `2007-12-24..2022-11-01` (3877) | 11.16% | 3.84% | 0.51 | 37.63% | 0.65 | 3.91x | PASS | 0.2076 | `fail_dev` | 826.1 | 1142.3 |
| `06_macro_risk_guard_composition.json` | `total_return` | `2007-12-21..2022-11-01` (3878) | 11.31% | 2.87% | 0.82 | 46.34% | 0.79 | 5.88x | PASS | 0.0003 | `pass_dev` | 326.0 | 1490.6 |

> 说明：合成数据仅用于端到端引擎回归与 Wave 3 `strategy-proto-v1.3` 耗时/语义验证，**绝不代表真实市场收益**。

### 2. 本地真实市场快照只读核查（`data/tradingboard.sqlite`，`mode=ro`，诚实披露）

在本地 SQLite 快照（`user_version=25`，严格只读打开）实测结果如下：
- **数据覆盖如实披露**：`dividends = 0`，`dividend_coverage = 0`；缺失 ETF 日线：`EFA, DBC, GLD, TLT, SHY` 及宏观序列 `BAA10Y`；已齐真实美股 Dev 日线（`2010-01-04..2022-11-30`，3,251 日）：`SPY, QQQ, IWM, IEF, XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV, XLY` 及 `US3M, VIX`。
- **规范 `total_return` 口径**：全部 6/6 模板按 fail-closed 协议阻断（`05_antonacci` 因 `missing_dividend_coverage` 阻断；`01..04, 06` 因缺失避险槽/跨资产 ETF 日线报 `insufficient_dev_dates`）。绝不伪造或以价格收益冒充全收益。
- **诊断 `price_return_only` 口径（明确不含分红与 `US3M` 现金利息）**：标的齐全的 `05_antonacci_dual_momentum_sector_rotation.json` 在真实 2011–2022 美股 Dev 区间完成完整证伪实测：

| Template | Basis | Dev Span (N) | CAGR(B) | Bench B | HAC SR | MaxDD | `e_bar` | Turn | MinTRL | `p_fam` | Verdict | S1 (ms) | Explore v1.3 (ms) |
|---|---|---|---:|---:|---:|---:|---:|---:|:---:|---:|---|---:|---:|
| `01_faber_spy_sma200_defense.json` | `price_return_only` | — | — | — | — | — | — | — | — | — | `FAIL-CLOSED` (missing `SHY` bars) | — | — |
| `02_carver_ewmac_cross_asset_cov_vol.json` | `price_return_only` | — | — | — | — | — | — | — | — | — | `FAIL-CLOSED` (missing `DBC/EFA/GLD/TLT/SHY`) | — | — |
| `03_ahl_donchian_breakout_cta.json` | `price_return_only` | — | — | — | — | — | — | — | — | — | `FAIL-CLOSED` (missing `DBC/GLD/TLT/SHY`) | — | — |
| `04_aqr_tsmom_vol_managed.json` | `price_return_only` | — | — | — | — | — | — | — | — | — | `FAIL-CLOSED` (missing `EFA/GLD/TLT/SHY`) | — | — |
| `05_antonacci_dual_momentum_sector_rotation.json` | `price_return_only` | `2011-01-05..2022-10-31` (2976) | 2.02% | 9.38% | -0.71 | 38.12% | 0.85 | 6.04x | FAIL | 1.0000 | `fail_dev` | 590.6 | 556.8 |
| `06_macro_risk_guard_composition.json` | `price_return_only` | — | — | — | — | — | — | — | — | — | `FAIL-CLOSED` (missing `SHY`/`BAA10Y`) | — | — |

> 失效条件与诚实解读：在真实 2011–2022 美股仅价格收益（不含分红与现金利息）样本下，`05_antonacci` 年化换手达 6.04x 且实测年化净收益 2.02% 显著跑输同暴露基准 Bench B（9.38%，HAC SR `-0.71`，`p_fam = 1.0000`），被引擎诚实证伪（`fail_dev`）。

### 3. 本地一键复现命令

```bash
# 1. 复现 15 年多状态合成市场基准（零数据库依赖、100% 确定性）
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  uv run --project backend python examples/strategies/run_dev_benchmarks.py --synthetic

# 2. 在已同步分红与跨资产 ETF 的真实数据库上复现（严格只读 mode=ro）
#    （若本地库未补齐，请先通过 tb data sync-symbols / sync-weekly / sync-dividends 同步公开数据）
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  uv run --project backend python examples/strategies/run_dev_benchmarks.py \
  --db data/tradingboard.sqlite --price-only-fallback
```
