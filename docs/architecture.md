# 架构（v17 `/max` · 4-Tab Daylight Precision Terminal + Core Quant Engine + Isolated DSH）

跨模块技术约定。各模块细分规则见 `docs/modules/`。

## 单口回环 Caddy 与双平面物理隔离

```text
[本机回环 ssh -L 4200 / Tailscale HTTPS -> :4200]
                    │
                    ▼
   ┌──────────────────────────────────────────┐
   │  Caddy Loopback Proxy (127.0.0.1:4200)   │  auto_https off，零公网端口，零注入 Token
   │   ├─ /ai/*  ─(flush_interval -1 SSE)─▶ 127.0.0.1:4201 (sidecar DSH)
   │   └─ /*     ─────────────────────────▶ 127.0.0.1:4202 (Core Quant Engine)
   └──────────────────────────────────────────┘
            │                        │
  TB_AGENT_TOKEN (白名单 HTTP)        │ 读写 data/tradingboard.sqlite
  DEEPSEEK_KEY                        ▼ (独占 TB_HUMAN_TOKEN)
   [DeepSeek API]              [Core: 0 LLM, 0 个人持仓, 0 浏览器写]
```

> 未启用 Caddy 时，Core 兼容直绑 `127.0.0.1:4200`；前端 [`frontend/src/api/sidecar.ts`](../frontend/src/api/sidecar.ts) 优先走同源 `/ai/*`，回环开发按需回退 `:4201`。

| 平面 | 进程与端口 | 凭据与权限 | 硬边界 |
| --- | --- | --- | --- |
| **Caddy 回环代理** | `tb-caddy-proxy.service`（`:4200`） | 零凭据 | `auto_https off`、`/ai/*` 无缓冲 SSE |
| **平面 1 · Core 量化核** | `uvicorn app.main:app`（`:4202` / 兼容 `:4200`） | 读写 `data/tradingboard.sqlite`（Migration #33 `user_version = 33`）；`TB_AGENT_TOKEN` vs `TB_HUMAN_TOKEN`（`human_only`） | `0 LLM`、`0 个人持仓`（已移除 `scripts/sync_private_bridge.py` 及定时模板；保留公共 ETF `/api/screens/holdings` `contains_personal_weights=false`）、浏览器 `0 useMutation` / `0 /api/*` 写、`0 内置新闻爬虫` |
| **平面 2 · Sidecar DSH** | `uvicorn sidecar.server:app`（`:4201`） | 仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE`（已移除个人 `%` 持仓叠加层） | 硬拒绝 `TB_HUMAN_TOKEN`/`GITHUB_TOKEN`/SQLite 直写；仅接受 `sidecar.ts` CSRF 校验 `POST /ai/{chat,actions/propose,actions/{id}/confirm,actions/{id}/cancel}`；执行 3 Permission Rings |

## 前端导航、悬浮 DSH 与粒度化拖拽协议

- **4-Tab 核心导航**：
  - `今日决策`（`/radar`，默认 `/` 入口）
  - `自选与估值`（`/portfolio`，`/valuation` 重定向至此）
  - `市场归因`（`/market`，子视图：宏观压力 / 板块轮动 / 波动与路径 / 流动性详情；`/options` 等旧路由重定向）
  - `量化信号`（`/quant` 实盘信号台 + `/quant/lab` 研究实验室）
- **悬浮半透明 DSH + 净空搜索**：
  - 全站仅保留右下角单个 **`问 DSH · ⌘I`** 触发器展开半透明悬浮 Copilot 浮层；
  - 顶栏 **`搜索 ⌘K`** 保持纯净检索功能，零混合 AI 对话入口。
- **粒度化上下文拖拽（`attachedModules`）**：
  - `<ModuleCard>` 与 `<DraggableContextBlock>` 支持拖拽任意板块或表格单行入 DSH；
  - `sidecar/context_pack.py` 强制 **`MAX_ATTACHED_MODULES = 5`**、**`MAX_MODULE_CONTEXT_BYTES = 2048` UTF-8 字节/块**、仅保留有限数值/字符串/布尔/空值标量（丢弃嵌套 dict/list/NaN/Inf），并转义包裹于 `<untrusted_module_context>`。
- **0-LLM `propose_watchlist_sync`**：
  - 通过 `POST /ai/actions/propose` 直接生成 Ring 1 确认卡（零 LLM 调用，零直写），仅允许 `{plan?, portfolio?, watch?, prune?, prune_watch?, prune_buckets?, raw_plan_text?, raw_portfolio_text?}`，任何额外字段（`weights`/`shares`/`amounts`）或非字符串元素返回 HTTP 422。

## 核心纯计算域（`backend/app/domain/`，零 I/O、零 `adjclose`、`BARE_IF_LIMIT = 0`）

| 模块 | 版本 | 职责 |
| --- | --- | --- |
| `macro_stress.py` | `macro-stress-v1` | 4 柱 × 2 指标因果宏观压力模型（扩展中位分位 + 滞回状态机） |
| `spx_path.py` | `spx-path-v1` | 原生每日 SPX 情景路径与周度先验（`FOMC/CPI/PCE/NFP` + `OpEx` + 早收 + `VIX9D/VIX` + `EWMA/Yang-Zhang`） |
| `rrg.py` | `v2` | 4 周平滑 RS-Momentum 轮动轨迹 |
| `pillars_production.py` | `pillars-production-v1` | P1 尾部覆盖层（`1.0×/0.5×/0.0×`）、P2 `SPX`/`QQQ` CTA（`TSMOM`）、P3 板块轮动与 200DMA 切换 |
| `strategy_spec.py` / `strategy_validation.py` | `strategy-proto-v1.0..v1.4` | 冻结纯 stdlib 账本连续性 + 扩展 v1.4 验证门禁（保留 `v1.0..v1.3` 哈希链逐字节兼容） |
| `val_lite.py` | `v1` | 纯 EDGAR + `REAL10Y`/`SPX_CAPE` 7 指标轻量估值（单主倍数 `pe`/`ev_sales`、4 客观红旗、ETF/20-F ADR/>210d 过期诚实 `na_reason`） |
| `valuation.py` / `dossier.py` / `edgar_facts.py` | `v2.0` / `dossier/1` | 完整 5Y 倍数带、Reverse-DCF、无状态情景计算与零 LLM `verify-grounding` 校验 |
| `macro_dimensions.py` / `quant_math.py` / `monte_carlo.py` / `portfolio_combiner.py` / `rotation_pullbacks.py` | — | 五维观察、统计诊断、向量化 MC、多策略组合合成与轮动回调结构 |

## 关键接口与 CLI 契约

- **核心只读屏幕 BFF**：
  - `GET /api/screens/radar`（含 `verdict_slot` `f(P1, P2, P3)`、`spx_path`、`watchlist_overview`/`watch_overview` 加法 `val_lite` 字段及统一中文 `watchlist_alerts`）
  - `GET /api/screens/valuation`（加法 `val_lite` 字段，100% 向后兼容 `tb.valuation.facts/1`）
  - `GET /api/screens/quick-fact/{symbol}`（与 `/radar` 共享中文触发器标题与 `<= 7d high` / `8..14d info` 财报阈值）
  - `GET /api/screens/production-signals`（`tb.production_signals/1`）
  - `GET /api/screens/spx-weekly-priors`（`tb.spx_weekly_priors/1`，CLI `tb snapshot spx-weekly-priors`）
  - `GET /api/screens/holdings`（仅公开 ETF 成分权重，`contains_personal_weights=false`）
  - `GET /api/screens/rotation-pullbacks`（CLI `tb schema rotation-pullbacks` / `tb snapshot rotation-pullbacks`）
  - `GET /api/calendar/macro`、`GET /api/screens/{market,macro-charts,volatility,breadth,sectors,sector,momentum,watchlist,research-inbox}`
- **被动推送与受控写（`TB_AGENT_TOKEN`）**：
  - `GET /api/news/briefs`、`POST /api/news/briefs`、`POST /api/news/metrics`（write-only Day-0 T+1 PIT `NEWS_*`）
  - `PUT /api/watchlist/sync`、`POST/PATCH/DELETE /api/watchlist/triggers*`、`PUT /api/valuation/dossiers/{symbol}`（`TB_HUMAN_TOKEN` 独占 OOS 揭封、`publish` 与 `promote`）
- **Sidecar DSH 接口（`/ai/*`）**：
  - `GET /ai/{health,daily-brief,synthesize,research-inbox,jobs/{id}}`（`daily-brief` 版本 `w17_clean_v3`，2 段正文、零内联哈希串）
  - `POST /ai/{chat,actions/propose,actions/{id}/confirm,actions/{id}/cancel}`（CSRF/Origin 守卫，仅 `frontend/src/api/sidecar.ts` 可调用）

## 目录概览

```text
backend/app/domain/      纯计算零 I/O（val_lite.py、macro_stress.py、spx_path.py、pillars_production.py 等）
backend/app/data/        SQLite store.py（Migration #33）与零 FMP 免费公开源适配器
backend/app/screens/     只读 BFF（radar/valuation/pillars/volatility/market/sectors/holdings/news/rotation_pullbacks 等）
backend/app/actions/     token 门控受控写（watchlist.py、pipeline/、backfill.py）
backend/app/cli/         `tb` 控制面 CLI（--db / --api 双通道、10 语义退出码）
sidecar/                 隔离 DeepSeek Harness（server.py、context_pack.py、tool_harness.py、action_store.py、tb_client.py）
frontend/src/            4-Tab React 19 + TS 5.9（readonlyGuard.test.ts 永久 gate_infra；仅 api/sidecar.ts 调 POST /ai/*）
ops/caddy/ & ops/systemd/  单口回环 Caddy 与 Core/Sidecar/Loop(a,b) 服务模板（无 private-bridge 定时器）
```

依赖方向：`cli / screens / actions → data → domain`（`sidecar/` 严禁 import `app.*` 或直写 SQLite）。
