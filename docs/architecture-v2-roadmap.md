# TradingBoard v2.3 架构与切片路线图

本文档承接 [PRD (v2.3)](PRD.md)、[工程治理与交付准则](GOVERNANCE.md) 与现有 [基础架构](architecture.md)，定义 TradingBoard 独立开源 6 页研究看板、无状态估值研究台、标准只读 CLI 消费契约，以及本地历史数据的只读索引方式。

## 1. 分层与消费关系

```text
+-----------------------------------------------------------------------+
| 外部私有消费层（可选，物理分离、不在本仓库内）                             |
|  - 私人交易助手（个人持仓 / IBKR 同步 / 仓位比例 / 双穿透风控 / 计划卡）  |
|  - 外部内容与复盘工作区（只读市场、广度与板块客观事实校验）                  |
+-----------------------------------+-----------------------------------+
                                    | Tier 1 可选上下文（只读 tb CLI / HTTP API）
                                    v
+-----------------------------------------------------------------------+
| tradingboard（本仓库：100% 独立可用研究看板 + 确定性引擎 + Operator Skill）|
|                                                                       |
|  Web 6 页研究台（TB-P2 / TB-P3 拆解落地）：                              |
|   [1 总览 Regime]  [2 市场广度与结构]  [3 波动/信用/期权 IV]              |
|   [4 聪明钱与轮动] [5 动量扫描]       [6 无状态观察池估值研究台]         |
|                                                                       |
|  核心纯函数与 CLI 引擎：                                                |
|   domain/（零 I/O 纯 Python）  tb CLI（JSON/MD 标准信封）  事件流回测引擎 |
|                                                                       |
|  +-----------------------------------------------------------------+  |
|  | 数据层：data/tradingboard.sqlite + data/legacy/（仅本机只读 mode=ro）|
|  | 同步器：FMP / 长桥 global 回退与熔断 / FRED / CBOE CSV（零持仓入库） |
|  +-----------------------------------------------------------------+  |
+-----------------------------------------------------------------------+
```

- **无环代码依赖**：`app/cli`、`app/screens`、`app/actions` 可依赖 `app/data` 与 `app/domain`（必要时经 `app/analysis`）；`app/data` 仅可依赖 `app/domain`；`app/domain` 不依赖任何其他层。
- **`domain/` 纯净原则**：零 I/O、零外部状态、纯 Python（不引入 `pandas` / `numpy`），所有算法带版本号与确定性基准测试。

## 2. 标准只读 CLI 消费契约

`backend/app/cli/` 提供 `tb` 入口（亦可 `cd backend && uv run python -m app.cli ...` 运行）。所有命令默认输出结构化 JSON（强制包含 `schema_version`、`command`、`as_of`、`generated_at`、`data`、`warnings` 标准信封），并统一支持 `--format md` 供人工直读：

| 命令 | 所属阶段 | 作用与边界 | 状态 |
| :--- | :--- | :--- | :--- |
| `tb snapshot market` | `V2-01` / `TB-P4` | 导出市场客观态度、风险结论、已挂出宏观事件提示与全部读数（零个人现金下限） | **已合入 `main`** |
| `tb snapshot breadth` | `TB-P1` | 导出 SP500 内部广度（≥95% 门禁 + 幸存者偏差声明）与大小盘等权背离 | **已合入 `main`** |
| `tb snapshot volatility` | `TB-P1` | 导出 CBOE IV 曲线、信用/流动性与 ETF 盘中大单流向代理 | **已合入 `main`** |
| `tb snapshot sectors` | `V2-01` | 导出 11 SPDR + 13 科技/AI 细分 + 风格 RS/RRG/资金流代理快照 | **已合入 `main`** |
| `tb snapshot holdings` | `TB-P1` | 只读导出公开 ETF（如 `ETF_BROAD`）成分权重与 `as_of`，不含任何个人持仓权重 | **已合入 `main`** |
| `tb momentum scan` | `V2-03`～`TB-P2.5` | 参数化扫描 SP500 + 自建科技篮子强趋势与回调候选（规则 `v4`） | **已合入 `main`** |
| `tb valuation facts --symbols ... --format json` | `TB-P3a` | 输出观察池客观财务质量、5 年关键倍数历史分位、30/90 天 EPS 修正方向与财报倒计时 | **已合入 `main`** |
| `tb valuation calc --spec <file.json> --format json` | `TB-P3a` | 纯函数无状态情景与击球区倍数反算，不读取个人持仓且**不落盘持久化** | **已合入 `main`** |
| `tb legacy check` | `TB-P4` | 只读校验本机 `data/legacy/` 历史数据索引与完整性覆盖（`mode=ro`） | **已合入 `main`** |
| `tb event-backtest --spec <file.json>` | `TB-P4` | 声明式宏观/微观事件组合回测，输出样本量、区间、多周期收益、胜率、最大回撤、对照与失效条件 | **已合入 `main`** |

## 3. v2.3 核心架构设计要点

### 3.1 前端 6 页精细拆分（取代旧“前端冻结”假设，`TB-P2`～`TB-P3`）

将原臃肿的 `MarketPage` 拆细并挂接重构后的无状态估值研究页，形成专注单一决策问题的 6 页体系（各自对应独立只读 `/api/screens/...` 契约，并彻底剥离 `tiers.py` 个人 `cash_floor` 展示）：
1. **页 1：`总览（Regime 驾驶舱）`** — 趋势 / 广度 / 波动 / 信用四维灯号（标明当日状态切换与 `as_of`）+ 过硬门槛宏观事件流提示（与 `TB-P4` 事件回测共用同一判定函数）。
2. **页 2：`市场广度与结构`** — `SPY / QQQ / IWM`、`RSP ÷ SPY`、`QQQ ÷ SPY`、`RUT ÷ NDX` 等权与大小盘背离 + SP500 内部广度（`20EMA / 50MA / 200MA` 占比、52 周新高-新低、进攻/防守比）；强制 **≥95% 成分覆盖率门禁**并在界面与 CLI 显式标注静态成分列表幸存者偏差。
3. **页 3：`波动、信用与期权 IV 曲线`** — CBOE 官方免费每日 CSV（`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW` 期限结构倒挂判定与 1Y/5Y 历史分位；SPX GEX 无可靠免费源，诚实暂不强做、仅在 schema 预留可选扩展槽）+ `MOVE` / `HY_OAS` / `HYG ÷ IEF` / `NFCI` / `SOFR` / `DXY` / `USDJPY` / 收益率曲线 / 铜金比 / 原油 / 黄金。
4. **页 4：`聪明钱与板块轮动`** — CFTC COT 机构持仓分位独立面板（`ES / NQ / 黄金 / 美债 / 美元`）+ 长桥核心指数 ETF 大单资金分布（`SPY / QQQ / IWM / RSP / HYG / TLT`，**强制诚实标注为「盘中大单/主动流向（ETF Block/Active Flow Proxy）」，严禁冒充一级市场官方申赎净流入**）+ 11 SPDR & 13 科技细分 RRG 轮动。
5. **页 5：`动量与扫描（Screener）`** — 承接已合入的 `MomentumPage`（`V2-03`～`V2-03h`），纳入 6 页统一导航。
6. **页 6：`观察池估值研究台（Stateless Valuation Studio）`** — 见 §3.3。

### 3.2 数据韧性与防雪崩改造（`TB-P0a`～`TB-P1`）

- **`TB-P0a`（Slice A 收口）**：`LONGBRIDGE_REGION=global` 全链路、FMP 200 空日线自动回退长桥、跨源重叠日收盘 >8% 尺度跳变阻断（`_scale_break`）、`AuthError` 修复引导、轻量日刷瘦身与 FMP 402/429 降级不拖垮长桥/FRED 退出码。
- **`TB-P0.5`（500 股日刷 429 雪崩根治）**：优先核实 FMP EOD Bulk 批量接口能力；若套餐不支持，则在 `app/data` / `app/actions/refresh.py` 落盘全局令牌桶限速 + 仅增量拉 `OVERLAP_DAYS` + 首次回补限额分批 + 长桥回退改单 worker 串行熔断，禁止并发放大或无限重试。
- **`TB-P1`（核心新源）**：接入 CBOE 官方免费每日 CSV 与长桥核心指数 ETF 大单资金流代理，补齐 SP500 内部广度指标（强制 ≥95% 覆盖率门禁）及公开 ETF 成分权重只读导出 CLI。

### 3.3 无状态观察池估值研究台（`TB-P3`）

- **前提剥离**：先移除遗留 `backend/app/screens/valuation.py` 中的个人策略字段（`play / ladder / decision / role / latest_plan` 耦合）及 `domain/valuation.py` 中的个人预设倍数，确保仓库内零个人论点、价格梯或仓位记录；观察池标的仅通过 CLI 参数或 `.gitignore` 隔离的 `.local/` 读取。
- **双视图与商业模式分型（100% 合成代号示例）**：
  1. **观察池横向对比表**：财务质量、5 年关键倍数历史分位、30/90 天分析师 EPS 一致预期上修/下修方向、下次财报倒计时；
  2. **单票客观估值详情与无状态情景计算器**：
     - **成熟盈利成长（`STOCK_GROWTH`）**：前瞻 PE 与自身 5 年分位、隐含增速反向体检、FCF Yield、SBC 稀释率；
     - **强周期（`STOCK_CYCLE`）**：PB 5 年分位、毛利率周期位置、正常化盈利倍数（**强制标红「高峰低 PE 陷阱」**）；
     - **高增速软件 / 高 CapEx 平台（`STOCK_SAAS`）**：EV/NTM Sales + Rule of 40，或 EV/EBITDA + P/OCF；
     - **新股 / 前瞻期成长（`STOCK_NEW`）**：PS + 营收增速 + 现金跑道（不强算无意义 PE）；
     - **共性近 4 季财务质检**：毛利率、经营现金流（CFO）、应收账款变化趋势。

### 3.4 事件流因子与参数化回测（`TB-P4`）

- 承接 [event-idea.md](research/event-idea.md) 与 [index-events.md](research/index-events.md)，不耦合旧 1.0 `domain/backtest.py` 或 `backtest_runs` 表。
- 复用 `domain/risk.py` 的 `forward_stats` 口径，所有判定函数必须带点时历史截断负向测试（防未来函数）；完整输出样本量、日期区间、对照组差异、多周期前瞻收益与最大回撤、胜率及失效条件。
- 总览页（页 1）仅展示通过预设硬门槛的触发信号，且与回测引擎共享同一份判定函数。

## 4. 本地历史数据只读基线

- 本机可选归档历史标的数据位于 `data/legacy/`（受 `.gitignore` 严格隔离，绝不入 Git）；`backend/scripts/import_legacy.py` 已在 `V2-00d` 清理本机默认路径并改为环境变量/命令行参数。
- 所有历史外部数据源一律以只读方式打开（SQLite 必须 `mode=ro`），绝不写入源目录；`TB-P4` 将提供 `tb legacy check` 只读索引与完整性校验。

## 5. 验证门控与阶段交付治理

- **`TB-P0b` 验证与机械门控底座**：基于 `pstack-antigravity` + `create-verification-skill` 实证生成 `.agents/skills/verify-tradingboard/`，并落盘 `tier-map.yaml`、`scripts/verify-smoke.sh`（`make verify-smoke`）与 `make land`（强制 `--no-ff`、`land/pre-<n>`、异构 Gemini 盲审校验、反自评 T1 升级、land 后冒烟失败自动 `git revert --no-edit -m 1 HEAD` 并写冻结锁）。
- 完整 PR 序列注册表、热点文件串行锁、Gemini 执行与异构非 Claude 盲审政策、T1/T2/T3 分级门控及四维打分卡，统一维护于 [GOVERNANCE.md](GOVERNANCE.md)。
