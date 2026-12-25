<div align="center">

# TradingBoard

**Open-Source AI-Native US Equity Macro, Signals & Valuation Terminal (`v17 /max`)**

开源美股宏观压力、三支柱生产信号与轻量估值终端 · 确定性量化核 + 物理隔离悬浮 DeepSeek Harness（DSH）

[![CI](https://github.com/archerthegoat/tradingboard/actions/workflows/ci.yml/badge.svg)](https://github.com/archerthegoat/tradingboard/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=0f172a)
![uv](https://img.shields.io/badge/Package-uv-DE5FE9)
![Ruff](https://img.shields.io/badge/Code%20Style-Ruff-D7FF64?logo=ruff&logoColor=111827)

</div>

---

TradingBoard 严格遵循 **「代码管事实与计算，LLM 管解读与交互」**：

- **确定性量化核（`backend/app/domain/`）**：零 I/O、零 `adjclose`、严格点时因果（`filed <= as_of`）、`BARE_IF_LIMIT = 0`；缺失数据诚实返回 `N/A` / `na_reason`，绝不补零或沿用前值。
- **100% 开源纯净、零私有持仓**：已移除 `scripts/sync_private_bridge.py`、私有桥定时器及个人 `%` 持仓叠加层；仅保留公共 ETF 持仓透明度接口（`GET /api/screens/holdings`，`contains_personal_weights=false`）。
- **物理隔离 DeepSeek Harness（`sidecar/` DSH）**：独立 `:4201` 进程（经 Caddy `:4200/ai/*` 无缓冲 SSE 代理），仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`；以右下角 **`问 DSH · ⌘I`** 半透明浮层交互（**`搜索 ⌘K`** 保持纯净搜索），支持 `<ModuleCard>` / `<DraggableContextBlock>` 拖拽上下文（最多 5 块、`≤ 2 KB/块`、`<untrusted_module_context>` 隔离）与 Ring 1 一键确认卡。

## 4-Tab 导航全景（v17 `/max`）

| # | Tab | 路由 | 核心能力 |
| :---: | --- | --- | --- |
| 1 | **今日决策** | `/` → `/radar` | 统一宏观定调槽 `f(P1, P2, P3)`、精简 2 段 DSH 日报（`w17_clean_v3`）、异常优先触发告警（统一中文标题 + `≤7d` 高 / `8–14d` 提示财报规则）、72h 催化简报与待审研究档案 |
| 2 | **自选与估值** | `/portfolio`（`/valuation` 重定向至此） | 0-LLM 手动自选池管理（`portfolio`/`plan`/`watch` 增删换桶与粘贴 Diff 预览，拒收权重/金额/股数）、**`val-lite` v1** 7 指标横向估值总表（含 4 客观红旗与诚实 `na_reason`）与中文触发器编排 |
| 3 | **市场归因** | `/market`（`/options` 等重定向至此） | **宏观压力**（`macro-stress-v1` 4 柱 + 8 行跨资产矩阵）、**板块轮动**（RRG v2 四周平滑 + `1D/5D` 资金流代理 + 广度）、**波动与路径**（`spx-path-v1` 原生情景路径 + IV 期限曲线）、**流动性详情** |
| 4 | **量化信号** | `/quant` + `/quant/lab` | **`/quant`（实盘信号台）**：P1 尾部覆盖层 / P2 `SPX`/`QQQ` CTA / P3 板块轮动实时信号；**`/quant/lab`（研究实验室）**：`strategy-proto-v1.4` 流水线、多策略组合、事件回测、蒙特卡洛与不可篡改 OOS 账本 |

## 核心保留接口与 CLI 速览

- **公开只读屏幕与 CLI**：
  - `GET /api/screens/production-signals`（`tb.production_signals/1`）
  - `GET /api/screens/spx-weekly-priors`（`tb.spx_weekly_priors/1`，`tb snapshot spx-weekly-priors`）
  - `GET /api/screens/holdings`（仅公开 ETF 权重，`contains_personal_weights=false`）
  - `GET /api/screens/rotation-pullbacks`（`tb schema rotation-pullbacks`）
  - `GET /api/calendar/macro`、`GET /api/screens/valuation`（含 `val_lite`）、`GET /api/screens/radar`（含 `val_lite`）
  - `tb valuation {facts,calc,dossier}`、`tb snapshot {market,breadth,volatility,sectors,holdings}`、`tb math *`、`tb strategies *`、`tb events *`、`tb ledger verify`
- **被动数据推送（`TB_AGENT_TOKEN`）**：
  - `GET /api/news/briefs`、`POST /api/news/briefs`、`POST /api/news/metrics`（write-only Day-0 T+1 PIT `NEWS_*`）
  - `PUT /api/watchlist/sync`（含 `portfolio`/`plan`/`watch`/`prune_buckets`，仅代码与桶）

## 快速开始

要求：[uv](https://docs.astral.sh/uv/)（Python 3.12）、Node.js 24、`sqlite3`。

```bash
git clone https://github.com/archerthegoat/tradingboard.git
cd tradingboard
UV_PYTHON_PREFERENCE=managed make install
grep -v '^TRADINGBOARD_DB=$' .env.example > .env
make seed
make refresh          # 免费公开源（Massive / Yahoo v8 / FRED / CBOE / CFTC / Nasdaq）
make refresh-spx      # 标普 500 + 自建科技篮子
make start            # http://127.0.0.1:4200
```

可选启动隔离 DSH Sidecar（仅配置 `TB_AGENT_TOKEN` 与 `DEEPSEEK_API_KEY` / `DEEPSEEK_KEY_FILE`）：

```bash
uv run --project backend uvicorn sidecar.server:app --host 127.0.0.1 --port 4201
```

## 质量门控

```bash
make check          # 静态检查 + 离线单测 + OpenAPI 契约漂移 + 前端类型/测试/构建
make verify-smoke   # 独立合成 SQLite 端到端冒烟验证
```

- **Backend & Sidecar**：`ruff check`、`ruff format --check`、`test_style.py`（`BARE_IF_LIMIT = 0`）、全量离线 `pytest`（含 PIT 因果截断、Zero `adjclose`、隐私与防注入隔离测试）。
- **Frontend**：`tsc --noEmit`、`vitest run`、`vite build`、`readonlyGuard.test.ts`（强制 `0 useMutation`、`0 api.(POST|PUT|DELETE|PATCH)`，仅 [`frontend/src/api/sidecar.ts`](frontend/src/api/sidecar.ts) 可发 `POST /ai/*`）。

## 文档索引

- [PRD（v17 `/max`）](docs/PRD.md) · [系统架构](docs/architecture.md) · [工程治理](docs/GOVERNANCE.md) · [部署指南](docs/deployment.md)
- [数据与更新](docs/modules/data.md) · [估值研究台](docs/modules/valuation.md) · [标准 CLI (`tb`)](docs/modules/cli.md)
- [开发规范](docs/conventions.md) · [CHANGELOG](CHANGELOG.md)

## 许可证与免责声明

本项目基于 [Apache License 2.0](LICENSE) 发布。仅用于确定性金融数据处理、宏观观察与量化研究工作流，**不构成任何投资建议，亦永不自动执行实盘交易**。
