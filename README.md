<div align="center">

# TradingBoard

**Standalone Open-Source US Equity Research Terminal — Deterministic Market Regime, Breadth, Options IV, Sector Rotation, Quality Momentum, Valuation Studio & Declarative Event Backtest Engine**

独立开源美股 7 页研究终端 · 确定性市场环境、内部广度、期权 IV、板块轮动、质量动量、估值研究台与事件流回测引擎

[![CI](https://github.com/archerthegoat/tradingboard/actions/workflows/ci.yml/badge.svg)](https://github.com/archerthegoat/tradingboard/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=0f172a)
![uv](https://img.shields.io/badge/Package-uv-DE5FE9)
![Ruff](https://img.shields.io/badge/Code%20Style-Ruff-D7FF64?logo=ruff&logoColor=111827)

</div>

---

TradingBoard 严格遵循 **「代码管事实与计算，LLM 管研究与判断」**（*Code owns facts and deterministic math; LLMs own research and judgment*）：

- **确定性纯软件计算底座**：核心计算层 [`backend/app/domain/`](backend/app/domain/) 以零 I/O 纯 Python 实现（不依赖 `pandas` / `numpy`），所有算法内置版本号、手算标准答案与点时截断防前瞻（Anti-Lookahead）单测；缺失数据一律显式标空与告警，**绝不补零、不沿用前值**。
- **零付费 FMP、零私密数据、开箱独立可用**：自 v2.4 起主链路彻底移除付费 FMP 依赖，全部采用免费公开/官方数据源；仓库不含任何个人持仓、券商/IBKR 凭据、自动下单或个人仓位策略。既可通过内置 7 页 Web 研究终端独立使用，也可通过标准只读 CLI（`tb`）、OpenAPI HTTP 接口与 [Operator Skill](.agents/skills/tradingboard-operator/SKILL.md) 供任何外部工作区或 AI 研究助手消费。

<p align="center">
  <img src="docs/assets/overview.png" alt="TradingBoard Market Regime Overview" width="100%" />
</p>

## 7 页研究看板全景（v2.5.5）

顶栏按「**市场环境 / 选股 / 规则实验**」三组呈现，内置 `1`–`7` 页面快捷键、`⌘K` 命令面板、`?` 快捷键速查表、`/` 搜索聚焦与 44px 数据新鲜度状态指示器（以下 7 项对应实装路由，均采用无个人持仓/成本的脱敏运行界面）：

| # | 页面 | 路由（快捷键） | 状态 | 对应只读 CLI | 核心能力 |
| :---: | --- | --- | :---: | --- | --- |
| 1 | **总览（Market Regime）** | `/overview`（`1`） | 已上线 | `tb snapshot market` | 趋势 / 广度 / 波动 / 信用四维客观灯号、日切变化、21/63 日同类状态历史前瞻统计、16 项宏观/风险/利率锚紧凑表、11 个 XL 板块条与过 63 日硬门槛宏观事件提示 |
| 2 | **广度与结构（Breadth）** | `/breadth`（`2`） | 已上线 | `tb snapshot breadth` | SP500 内部广度（`20EMA / 50MA / 200MA` 占比、52 周净新高，强制 **≥95% 成分覆盖率门禁** + 幸存者偏差显式标注）、大小盘等权背离（`SPY/QQQ/IWM/RSP`、`RSP÷SPY`、`QQQ÷SPY`、`RUT÷NDX`）与进攻/防守比 |
| 3 | **波动与信用（Volatility & Credit）** | `/volatility`（`3`） | 已上线 | `tb snapshot volatility` | CBOE 官方免费 6 条期权 IV 期限曲线（`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW`）今日/1 周/1 月三线对比、倒挂判定与 1Y/5Y 分位（SPX GEX 诚实预留扩展槽不硬凑）、信用与流动性（`MOVE`、`HY_OAS`、`HYG÷IEF`、`NFCI`、`SOFR`、美债曲线、`DXY`、`USDJPY`、铜金比/原油/黄金） |
| 4 | **聪明钱与板块（Smart Money & Sectors）** | `/sectors`（`4`） | 已上线 | `tb snapshot sectors`<br/>`tb snapshot holdings` | 标准 11 大行业（`XL*`）+ 13 个科技/AI 细分（含 DRAM / 光通信 / 服务器 / NeoCloud 自建等权篮子）+ 7 风格相对强弱与周/日线 RRG（58/42 停靠检视）、CFTC COT 周度持仓分位（`ES/NQ/GC/ZN/DX`）与核心指数 ETF 盘中大单流向代理（诚实标注 `Block/Active Flow Proxy`，绝非一级市场申赎净流入） |
| 5 | **动量榜（Momentum）** | `/momentum`（`5`） | 已上线（v4） | `tb momentum scan` | **中期波段质量动量 v4**（SP500 + 自建科技篮子满 253 日准入；`63/126/252` 对数回归斜率 × $R^2$ ÷ $\sqrt{\text{下行波动}}$，1%/99% 缩尾与二次标准化）、官方静态 GICS 11 行业 Top 3 强板块、Stage-2 趋势判定、前 10 精选回调买点（最多 2 只）、7 列精简 / 15 列专家视图（`?view=expert`）与停靠检视 |
| 6 | **估值研究台（Valuation Studio）** | `/valuation`（`6`） | **已上线**（v2.5） | `tb valuation facts`<br/>`tb valuation calc`<br/>`tb valuation dossier` | 观察池横向对比、SEC EDGAR 点时 GAAP 财报事实与近 4 季财务质检、4 类商业模式客观分型（成熟盈利 / 强周期含**高峰低 PE 陷阱**标红 / 高增 SaaS 与高 CapEx / 新股前瞻）、100% 无状态情景计算器与 3×3 敏感性矩阵、已发布研究档案（`dossier/1`：Bear–现价–Bull 轨道、17 项白名单重定价/失效触发器、同业对标；Pydantic `extra="forbid"` + 仓位/挂单黑名单硬拒收） |
| 7 | **事件实验室（Event Lab）** | `/events`（`7`） | **已上线**（v2.5） | `tb event-backtest`<br/>`tb legacy check` | 声明式宏观/风险渠道/板块多条件规则编辑器（6 种零前瞻条件原语 + 禁词校验）、全历史点时回测记分卡（5/21/63 日收益/胜率/回撤、对照组、独立触发段防过拟合警示、63 日硬门槛锁定底线）与一键挂出/撤下至总览页 |

<details>
<summary><b>展开查看其余 6 页脱敏实机截图（均在清空 <code>localStorage</code>、无书签/地址栏、仅含公开指数与中性示例 <code>AAPL</code> 下截取）</b></summary>

<br/>

| 广度与结构 (`/breadth`) | 波动与信用 (`/volatility`) |
| :---: | :---: |
| ![Breadth](docs/assets/breadth.png) | ![Volatility](docs/assets/volatility.png) |
| **聪明钱与板块 (`/sectors`)** | **动量榜 v4 (`/momentum`)** |
| ![Sectors](docs/assets/sectors.png) | ![Momentum](docs/assets/momentum.png) |
| **估值研究台 (`/valuation?symbols=AAPL`)** | **事件实验室 (`/events`)** |
| ![Valuation](docs/assets/valuation.png) | ![Events](docs/assets/events.png) |

</details>

## 系统架构

```mermaid
flowchart LR
    subgraph Sources["零 FMP 免费数据源（只读拉取 · 接缝校验 · 限速熔断）"]
        MASSIVE["Massive Free API\n美股/ETF 日线 & FX/DXY"]
        YAHOO["Yahoo v8 Chart\n零 Key 默认日线 / 宏观"]
        PUBLIC["FRED / CBOE / CFTC\n宏观 · IV 曲线 · COT"]
        EDGAR["SEC EDGAR / Nasdaq / SSGA\n点时财报 · 日历 · 持仓"]
        LB["Longbridge CLI（可选）\n指数日线 & 盘中大单代理"]
    end

    DB[("本地单文件 SQLite\ndata/tradingboard.sqlite\nWAL · ReadConn query_only=ON\nMemo v2 ETag / GZip")]

    subgraph Domain["backend/app/domain（零 I/O 纯 Python · 点时防前瞻）"]
        REGIME["Market Regime & Breadth\n四维状态 · >=95% 内部广度"]
        ROT["IV Curve & Sectors RRG\n期限结构 · 11 XL + 13 细分"]
        MOM["Momentum Quality v4\n63/126/252 斜率xR2/下行波"]
        VAL["Valuation & Dossier v1\nEDGAR 事实 · 无状态反算 · 档案"]
        EVT["Event Backtest v1\n声明式规则 · 63 日硬门槛"]
    end

    subgraph Surfaces["双出口（只读复用同一纯计算核心）"]
        WEB["FastAPI + React 19\n7 页研究终端 127.0.0.1:4200"]
        CLI["Standard Read-Only CLI\ntb JSON 信封 / Markdown"]
    end

    EXT["可选外部工作区 / AI 研究助手\n（个人持仓、仓位与交易计划均在仓外）"]

    Sources --> DB --> Domain
    Domain --> WEB
    Domain --> CLI
    CLI --> EXT
    WEB -. "OpenAPI / Skill" .-> EXT
```

## 零 FMP 免费数据源与环境变量

自 **v2.4.2a / v2.4.2b** 起，默认刷新链路与 `POST /api/data/refresh` **零付费 FMP 依赖**（即使 `.env` 留有旧 `FMP_API_KEY` 也不会发出任何 FMP 请求；仅在显式指定 `--source fmp` 时作为可选历史回退）。下表仅列出环境变量名称（绝不入库任何真实凭据）与诚实的服务条款（ToS）说明：

| 数据源 | 所需环境变量 | 覆盖数据与刷新机制 | 费用与 ToS 诚实说明 |
| --- | --- | --- | --- |
| **Massive**（原 Polygon.io） | `MASSIVE_API_KEY`（可选，兼容 `POLYGON_API_KEY`）<br/>`MASSIVE_HISTORY_DAYS`（默认 `720`）<br/>`MASSIVE_ALLOW_SAME_DAY`（默认 `0`） | 配置后 `--source massive` 自动启用：`grouped/stocks` 单次请求覆全美股/ETF/ADR 拆股调整日线（美东午夜 00:00 解锁 EOD，5 req/min）+ `grouped/fx` 外汇并按 ICE 官方 6 货币对公式纯域合成 `DXY` | 官方 `$0/mo` Stocks & Currencies Basic 免费档；须自行注册并遵守 Massive Free Tier 非商用/个人研究条款与速率/延迟限制 |
| **Yahoo Finance v8** | 无需 Key（未配 `MASSIVE_API_KEY` 时为默认日线/宏观源）<br/>`TB_ENABLE_YAHOO_ESTIMATES`（默认 `0` 关闭） | 原生 `httpx` 单 worker 限速（1.5 req/s ±30% 抖动 + 429/999 退避熔断）拉取拆股调整日线与宏观代理；显式开启 `TB_ENABLE_YAHOO_ESTIMATES=1` 时独立写入非官方一致预期（前端标 `非官方`） | **非官方公开接口**，仅供个人非商用学习与本地研究；云服务器/机房 IP 易触发 429 限流，不提供 SLA 保证 |
| **SEC EDGAR** | `SEC_USER_AGENT`（拉取 GAAP 财报时必填，格式 `"AppName/Version contact@example.com"`） | 官方 `company_tickers.json`、`submissions` 新报表门控与 `companyfacts` 点时 GAAP 财报事实（≤8 req/s，`filed <= as_of` 防重述前瞻；20-F IFRS 诚实标注暂不支持） | 美国 SEC 官方免费公开数据；须严格遵守 SEC Fair Access Policy（声明有效联系方式 `User-Agent`、速率 ≤10 req/s） |
| **FRED**（圣路易斯联储） | 无需 Key（直读公开 CSV；可选 `FRED_API_KEY`） | `DGS3MO / DGS2 / DGS10 / DGS30`、`DFII10`、`BAMLH0A0HYM2`（HY OAS）、`NFCI`、`SOFR`、`VXVCLS`、`DCOILWTICO`（WTI）；`--source massive` 下美债收益率与 WTI 优先走 CNBC T+0（FRED 保留为长期历史与未切源回退），看板与事件 `VIX ÷ VIX3M` 优先消费更新鲜的官方 `CBOE_VIX3M` | 官方免费公开序列；部分第三方授权序列（如 ICE BofA HY OAS）仅限个人研究，须遵守 FRED 及原始发布方条款 |
| **CBOE 公开 CSV** | 无需 Key | 官方每日 CSV：`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW` 期权 IV 曲线与 `RUT` 历史日线 | CBOE 公开延迟历史数据，仅供个人研究参考，禁止二次商用分发 |
| **CFTC COT Open Data** | 无需 Key | 官方 Legacy Futures Only Socrata API：`ES / NQ / GC / ZN / DX` 周度非商业持仓分位 | 美国商品期货交易委员会公开政府数据（Public Domain） |
| **免费辅助直源与可选长桥** | `LONGBRIDGE_REGION=global`（可选）<br/>`LONGBRIDGE`（可选自定义路径） | **Nasdaq** 未来 21 天财报日历（非官方）；**SSGA** 官方每日 `.xlsx` 覆 14 只 SPDR ETF 前 15 持仓（无免密直源发行方诚实标缺，零反爬绕过）；**CNBC Harmony**（`--source massive` 下 `MOVE`/`COPPER`/`WTI` 与 `US3M/US2Y/US10Y/US30Y` T+0 日线，含 7 日接缝校验）；**Longbridge CLI**（可选本机 OAuth，服务 `SPX/NDX/DJI/VIX` 不复权日线、30 日 120 标的预算制备用日线与盘中大单流向代理） | Nasdaq / CNBC 为非官方公开接口，仅供个人研究；SSGA 为发行方公开文件；Longbridge 须遵守长桥 OpenAPI 与行情授权条款，且盘中大单严禁冒充一级市场申赎净流入 |

> 其他可选运行时环境变量：`TRADINGBOARD_DB`（自定义 SQLite 路径，默认 `data/tradingboard.sqlite`）、`TB_WRITE_TOKEN`（可选 Bearer Token，用于保护 `/api/valuation/dossiers/*` HTTP 写入端点）。

## 快速开始（经全新 `git clone` 实测）

环境要求：[uv](https://docs.astral.sh/uv/)（托管 Python 3.12）、Node.js 24、`sqlite3`。

```bash
# 1. 克隆仓库并安装前后端依赖（Ubuntu 24.04 等系统请保留 UV_PYTHON_PREFERENCE=managed）
git clone https://github.com/archerthegoat/tradingboard.git
cd tradingboard
UV_PYTHON_PREFERENCE=managed make install

# 2. 生成本地 .env（仅存本地，绝不入 Git）
# 注意：若使用默认 SQLite 路径，请移除/注释留空的 TRADINGBOARD_DB= 行，避免空路径覆盖默认值
grep -v '^TRADINGBOARD_DB=$' .env.example > .env
# 按需在 .env 中填入免费 MASSIVE_API_KEY、SEC_USER_AGENT="TradingBoard/2.5 you@example.com" 等

# 3. 初始化本地 SQLite 与内置跟踪指数/板块名单
make seed

# 4. 首次零 FMP 刷新数据（无任何 Key 也可直接跑默认 Yahoo v8 + FRED + CBOE + CFTC）
make refresh                         # 核心日线、宏观、FRED、CBOE IV、CFTC COT 与 Nasdaq 日历
make refresh-spx                     # 增量补齐标普 500 + 自建科技篮子（用于广度门禁与动量榜 v4）
make refresh-fundamentals            # 可选：配置 SEC_USER_AGENT 后拉取观察池 SEC EDGAR 财报事实

# 5. 构建前端并启动本地 7 页研究终端（默认仅监听 http://127.0.0.1:4200）
make start                           # 临时前台运行
# macOS 常驻与定时刷新：make serve-install && make schedule-install
# Linux systemd 托管与安全发布闭环：详见 docs/deployment.md
```

## 标准只读 CLI（`tb`）

所有 `tb` 命令严格**只读打开 SQLite**，默认输出带 `schema_version` / `command` / `as_of` / `generated_at` / `data` / `warnings` 的标准 JSON 信封，加 `--format md` 输出人工直读 Markdown（亦可直接 `uv run python -m app.cli ...`）：

```bash
cd backend

# 1. 市场环境、广度、波动/IV、板块 RRG 与公开 ETF 权重只读快照
uv run tb snapshot market --format md
uv run tb snapshot breadth --format md
uv run tb snapshot volatility --format md
uv run tb snapshot sectors --format md
uv run tb snapshot holdings --etf SPY,XLK --format md

# 2. 动量榜 v4（中期波段质量动量）与点时无前瞻历史回放
uv run tb momentum scan --top 20 --format md
uv run tb momentum scan --sector-scope strong_xl --only-pullback --format md
uv run tb momentum scan --as-of 2026-11-20 --top 15 --format md

# 3. 观察池估值事实、无状态情景计算与只读研究档案查询
uv run tb valuation facts --symbols AAPL,MSFT --format md
uv run tb valuation calc --spec scenario.json --format md
uv run tb valuation dossier list --format md

# 4. 声明式事件流历史回测（不写库）与可选本地历史源只读核查（SQLite mode=ro）
uv run tb event-backtest --spec event.json --format md
uv run tb legacy check --format md
```

## 工程质量与 CI/CD 门控

开发联调使用 `make dev`（后端 `8000` + Vite `5173`）。本地与 GitHub Actions（[`.github/workflows/ci.yml`](.github/workflows/ci.yml)）执行同一套**零联网**质量门控：

```bash
make check          # 静态检查 + 离线单测 + OpenAPI 契约零漂移 + 前端类型/测试/构建
make verify-smoke   # 独立临时合成 SQLite + 非 4200 端口端到端隔离冒烟验证
```

| 门控 | 内容 |
| --- | --- |
| **Workflow YAML Guard** | `make check-workflows` 校验 `.github/workflows/*.yml` 语法、重复键与结构合法性 |
| **Backend Lint & Style** | `ruff check`、`ruff format --check`、`tests/test_style.py`（`BARE_IF_LIMIT = 0`，强制所有 `if/elif` 显式闭合 `else`） |
| **Backend Tests** | `pytest -q`（`filterwarnings = ["error"]`）全量离线单测：算法手算基准、点时截断防前瞻、数据源接缝校验与熔断、CLI 契约、隐私黑名单与 Bot PR 守卫 |
| **API Contract Drift** | `make check-api` 校验 `openapi.json` 与 `frontend/src/api/schema.d.ts` 零漂移 |
| **Frontend Checks** | `tsc -b` + `vitest run` + `vite build` |
| **Privacy & PR Guards** | CI 自动阻断 `.env`、`data/`、`.local/`、`ibkr-sync/` 及本机绝对路径入库，并运行 fail-closed `bot-path-guard` |
| **Tag Release** | 推送 `v*` Annotated Tag 自动触发 [`.github/workflows/release.yml`](.github/workflows/release.yml) 全量校验并构建发布产物 |

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [CHANGELOG](CHANGELOG.md) | `v1.0.0` 至 `v2.5.x` 按切片整理的完整变更记录 |
| [PRD](docs/PRD.md) | 产品定位、数据诚实不变量、页面体系与明确不做清单 |
| [工程治理与交付准则](docs/GOVERNANCE.md) | 模块边界、PR 序列注册表、热点文件锁、异构盲审与 `make land` 分层门控 |
| [架构路线](docs/architecture-v2-roadmap.md) & [基础架构](docs/architecture.md) | 分层依赖、标准 CLI 契约、前后端约定与可迁移性约束 |
| [数据与更新](docs/modules/data.md) | 零 FMP 数据源链路、拆股自愈、接缝隔离与新鲜度 SLA 门控 |
| [动量榜 v4](docs/modules/momentum.md) & [估值研究台](docs/modules/valuation.md) & [事件实验室](docs/modules/events.md) | 核心算法公式、点时防前瞻规则、硬门槛底线与研究档案契约 |
| [标准 CLI (`tb`)](docs/modules/cli.md) & [Operator Skill](.agents/skills/tradingboard-operator/SKILL.md) | JSON/Markdown 信封契约、退出码与外部助手即插即用规范 |
| [部署指南](docs/deployment.md) & [开发规范](docs/conventions.md) | Linux `systemd` 托管、只读 Deploy Key 一键发布闭环与日常命令 |

## 许可证 / License

本项目采用 [Apache License 2.0](LICENSE) 开源许可协议发布。

Licensed under the [Apache License, Version 2.0](LICENSE).

## 免责声明 / Disclaimer

> **Not investment advice / 非投资建议**
>
> TradingBoard is an open-source, local-first software project for deterministic financial data processing, market regime observation, and quantitative research workflows. **Nothing in this repository, its web interface, CLI outputs, valuation calculators, or event backtests constitutes investment, financial, trading, tax, or legal advice**, nor a recommendation or solicitation to buy, sell, or hold any security or derivative.
>
> TradingBoard **never executes orders** and does not integrate with live brokerage order routing. Third-party market and fundamental data sources may be delayed, incomplete, revised, or subject to upstream terms of service and rate limits. Historical backtest statistics do not guarantee future performance. You are solely responsible for your own research, compliance with upstream data providers' Terms of Service, and all investment decisions.
>
> 本项目仅为开源本地研究与确定性数据处理软件工具，**不构成任何投资、理财、交易、税务或法律建议**。本系统永不自动下单，历史统计与回测结果不代表未来表现，第三方数据不保证实时性与完整性。使用者须自行遵守各上游数据源服务条款，并独立承担全部研究与决策责任。
