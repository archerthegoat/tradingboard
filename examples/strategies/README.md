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

## 使用方式（只读 Dev 描述性试算 / 按需入库）

1. **无状态只读 Dev 试算（零写库、零 FDR 污染，强制物理截断于 OOS 封存日前）**：

```bash
# 通过本地服务 API 运行（需先启动 TradingBoard 服务）
uv run --project backend tb strategies backtest \
  --spec examples/strategies/01_faber_spy_sma200_defense.json \
  --api http://127.0.0.1:4200

# 或直连只读 SQLite 数据库运行
uv run --project backend tb strategy backtest \
  --spec examples/strategies/06_macro_risk_guard_composition.json \
  --db data/tradingboard.sqlite
```

2. **显式保存为草稿并进入完整验证流水线（可选）**：

```bash
uv run --project backend tb strategies create \
  --key faber_spy_sma200_defense \
  --spec examples/strategies/01_faber_spy_sma200_defense.json \
  --api http://127.0.0.1:4200
```

> 提示：所有模板均声明 `return_basis = "total_return"` 与 `fill_convention = "next_open"`，运行前请确保数据库已同步对应 ETF 的日线行情与分红覆盖（`dividend_coverage`），以及 `US3M`、`BAA10Y`、`VIX` 等公开宏观序列。
