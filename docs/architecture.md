# 架构（v8.0 · Single-Port Loopback Caddy + Core Quant Engine + Active DeepSeek Sidecar）

跨模块的技术约定。各模块自己的接口、表和计算规则写在 `docs/modules/` 对应文档里。参考依据见 [设计参考](design-references.md)。

## 单口回环 Caddy 与双平面物理隔离架构

TradingBoard v8.0 在保持进程、凭据与写权限**严格物理隔离**的前提下，引入单口回环 Caddy 反代层解决双端口/Tailscale 跨源断裂问题，并将隔离 Sidecar 升级为受三环权限（3 Permission Rings）约束的 **Active DeepSeek Command Harness**：

```text
[Mac 单口隧道 ssh -L 4200:127.0.0.1:4200]   或   [移动端 / 多端 Tailscale HTTPS -> :4200]
                              │
                              ▼
         ┌─────────────────────────────────────────┐
         │  Caddy Loopback Proxy (127.0.0.1:4200)  │  <-- 零公网端口，auto_https off，零注入 Token
         │   ├─ /ai/*  ──(flush_interval -1 SSE)──▶ 127.0.0.1:4201 (tb-ai-sidecar.service)
         │   └─ /*     ───────────────────────────▶ 127.0.0.1:4202 (tradingboard-server.service)
         └─────────────────────────────────────────┘
                     │                        │
      TB_AGENT_TOKEN │ (仅白名单 HTTP)         │ 读写 data/tradingboard.sqlite
      DEEPSEEK_KEY   ▼                        ▼ (独家持有 TB_HUMAN_TOKEN)
       [DeepSeek / SMTP]               [Core Quant Engine (0 LLM, 0 个人持仓)]
```

> **向后兼容**：未启用 Caddy 的本机或单机环境仍可将 Core 直绑 `127.0.0.1:4200`（`deploy-linux.sh` 自动检测 `tb-caddy-proxy.service` 决定探活 `4202` 或 `4200`）；前端 [`frontend/src/api/sidecar.ts`](../frontend/src/api/sidecar.ts) 优先探测同源 `/ai/health`（Caddy `:4200` / Vite `:5173` 零 CORS），在回环主机上收到 `404`/非 JSON 时平滑回退 `:4201`。

| 平面 | 进程与端口 | 凭据与读写权限 | 硬边界 |
| --- | --- | --- | --- |
| **入口层 · Caddy 回环反代** | `tb-caddy-proxy.service`（`127.0.0.1:4200`，`MemoryMax=128M`） | **零凭据**（`Caddyfile` 严禁注入任何 `X-TB-*` Token） | `auto_https off`、零公网监听；`/ai/*` 启用 `flush_interval -1` 真无缓冲 SSE |
| **平面 1 · 确定性量化核心（Core）** | `uvicorn app.main:app`（`127.0.0.1:4202`，无 Caddy 时 `:4200`） | 读写单一 SQLite `data/tradingboard.sqlite`（Migration #28 `user_version = 28`）；双密钥鉴权 `TB_AGENT_TOKEN`（读/刷新/推送/Dev 试算/受控辅助写）vs `TB_HUMAN_TOKEN`（独占 OOS 揭封/`publish`/`promote`，`TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed） | **`0 LLM`**、**`0 个人持仓`**（拒收股数/成本/净值/账号）、浏览器侧 **`0 useMutation` / `0 /api/*` 写请求**、**`0 内置新闻爬虫`** |
| **平面 2 · Active DeepSeek Command Harness & Notifier** | `uvicorn sidecar.server:app`（`127.0.0.1:4201`，复用 `backend/.venv`）+ `sidecar/notifier.py` | **仅持** `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE` + 可选只读纯百分比 `TB_PRIVATE_HOLDINGS_FILE` + 可选标准库 SMTP 凭据（`TB_SMTP_PASSWORD_FILE`） | **硬拒绝/忽略 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与 SQLite 直接写盘**；仅接受来自唯一受限客户端 `frontend/src/api/sidecar.ts` 的 CSRF/Origin 校验 `POST /ai/chat` 与 `POST /ai/actions/{id}/{confirm,cancel}`；严格执行 **3 Permission Rings** 与邮件硬隐私脱敏 |

### 三环权限模型（3 Permission Rings）

| 权限环 | 范围与动作 | 认证与门控机制 |
| --- | --- | --- |
| **Ring 0（自动只读与无状态计算）** | 读取 Core 只读 BFF、五维观察遥测、板块/估值/研报只读事实、无状态 `tb math` 与无落库蒙特卡洛预览 | AI 自动调用，零库写入、零 FDR 账本消耗；外部新闻包裹 `<untrusted_news_data>` 并强制输出确定性 `tb_data_hash` |
| **Ring 1（人类 1-Click 确认受控写）** | 增改删/批量写 `watchlist_triggers`、同步 `plan/portfolio`、保存 `pinned_portfolio_presets`、推送 `news_briefs`、执行 Dev 阶段 `qualify` / MC `--save`、提交 `pending_review` 买方研报或执行 `/decide` 审核 | AI 仅能提出带 `proposal_id` + `confirm_nonce` + diff 预览与账本提示的 **1-Click Human Confirm Card** → 人工点击后由 `sidecar.ts` 发送 CSRF 保护的 `POST /ai/actions/{id}/confirm` → Sidecar 持 `TB_AGENT_TOKEN` 执行白名单 Core 接口 → 返回 `new_generation` 与 `invalidate_scopes` → React Query **`<200ms`** 精准失效重刷 |
| **Ring 2（物理不可达硬禁区）** | `TB_HUMAN_TOKEN` 独占操作（OOS 揭封 `promote-check`、事件 `publish`、策略 `promote`）、任何 shell/`git`/源码写操作、券商下单或交易执行、原始美元净值/现金/股数/成本/账号文件 | Sidecar 进程不持有对应凭据且无执行通道（发现 `TB_HUMAN_TOKEN`/`GITHUB_TOKEN` 即 fail-closed 拒启/拒发） |

外部私有工作站经由通用单向同步桥 [`scripts/sync_private_bridge.py`](../scripts/sync_private_bridge.py) 与两平面单向对接：券商快照在本地剥离全部美元/净值/成本/账号/股数后仅输出纯百分比 `holdings_weights.json` 给 Sidecar `:4201`；TradingView `plan`/`portfolio` 导出清单与本地 GrokBot 催化简报/日频指标经 `TB_AGENT_TOKEN` 推送至 Core 被动接口。

## 技术栈

| 层 | 选择 |
| --- | --- |
| 量化核心后端（`:4202` / 兼容 `:4200`） | Python 3.12（uv 管理）、FastAPI、Pydantic v2、标准库 `sqlite3`、httpx、PyPI `numpy>=2.2` + `scipy>=1.15`（数值量化、协方差/PCA、因果 GARCH、向量化蒙特卡洛、多策略组合合成器 `portfolio_combiner`、确定性雷达态势 `radar_synthesis`、**v8.0 五大开源蒸馏观察维度 `macro_dimensions`** 与 `strategy-proto-v1.3` 50× 向量化验证引擎；冻结 `v1.0`/`v1.1`/`v1.2` 账本耦合纯 stdlib 模块确保 SHA-256 哈希链逐字节连续；systemd 与 CI 统一单线程 BLAS `OPENBLAS/OMP/MKL_NUM_THREADS=1`） |
| Active DeepSeek Sidecar & Notifier（`:4201`） | 独立 ASGI 服务 `sidecar/`：纯标准库 `urllib` OpenAI 兼容流式客户端（`DEEPSEEK_API_BASE`、`DEEPSEEK_FAST_MODEL=deepseek-chat`、`DEEPSEEK_DEEP_MODEL=deepseek-reasoner`，可无代码切换 DeepSeek V4）、`<30k` token 上下文包（`pack_hash` + `<untrusted_news_data>` 隔离）、fail-closed 纯百分比 `holdings_overlay`、三环工具与确认编排（`POST /ai/chat` SSE + `POST /ai/actions/{id}/{confirm,cancel}` + `GET /ai/jobs/{id}`）、自主买方双代理研究编排（Analyst + 零上下文 Bear-Stress Critic + Core `verify-grounding`）及 100% 标准库 SMTP/Gmail 推送器 `sidecar/notifier.py` |
| 单口回环代理与定时隔离 | 单二进制 **Caddy**（`127.0.0.1:4200`，`ops/caddy/Caddyfile.tmpl` + `tb-caddy-proxy.service.tmpl`）+ 单台 Ubuntu 24.04 LTS（`2 vCPU / 8 GB RAM + 2 GB swap`）按 CST 错峰隔离运行 Core、Sidecar、Daily Digest、Loop (b) 与 `tb-agent` Loop (a)（详见 [deployment.md](deployment.md)）；本机兼容 macOS `launchd` |
| 外部数据与被动推送 | 零付费 FMP 公开管道：Massive、Yahoo v8（含 `events=div,split` 分红事实）、FRED、CBOE、CFTC、SEC EDGAR（含 `40-F`）、长桥命令行 `longbridge`（65 只自定义赛道成分股纳入核心日频 `flow_snapshots` 预算），详见 [data](modules/data.md)；**零内置新闻/社交爬虫**，仅暴露 `TB_AGENT_TOKEN` 门控被动推送接口 `PUT /api/watchlist/sync`、`POST /api/news/briefs`、`POST /api/news/metrics`（Day-0 T+1 PIT `NEWS_*`） |
| 前端 | Vite、React 19、TypeScript 5.9、TanStack Query、React Router、Tailwind CSS；**v8.0 Obsidian Telemetry** 深空暗色单主题（`#03050F` 画布 / `#0A0D16` 发丝线板面、`--text-hero: 2.25rem`、`≥12px` 底线、零盒套盒、克制 Glow）；**3-Tab 核心导航**（`市场` · `实战雷达` · `量化验证`，`/valuation` 重定向至 `/radar` + 全局 Ticker Inspector 抽屉）；全站强制 `0 useMutation` 与 `0 api.(POST\|PUT\|DELETE\|PATCH)`，仅 T1 文件 `frontend/src/api/sidecar.ts` 可发 CSRF 保护的 `POST /ai/*`（由 `gate_infra` `frontend/src/readonlyGuard.test.ts` 静态锁死） |
| 图表与叙事动效 | **零新增第三方图表库**：统一采用 `lightweight-charts` v5（`minBarSpacing=0.05`、`TimeRange` 同步对齐、Canvas Primitive）+ 纯 SVG/CSS GPU 动效（8 维宏观遥测星盘、流动性拓扑流、可回放 12W RRG 星轨、真三态广度热浪带×三环倒带与真实蒙特卡洛路径扇）；所有大板块统一包裹 `<TelemetryPlate>`（1 句动态人话判词 + `? 怎么看` + `✦ AI 解读此图` 桥接 `<AiWorkspaceContext>`） |
| 契约 | FastAPI 导出 `openapi.json` → `openapi-typescript` 生成前端类型 → `openapi-fetch` 统一只读调用（前端不绕过契约手写重复类型） |
| 存储与 100× 缓存 | 单个 SQLite 文件 `data/tradingboard.sqlite`（**Migration #28 `user_version = 28`**，不入库）：WAL + `synchronous=NORMAL`、线程局部只读连接池（`query_only=ON`、`1 GiB` `mmap`）与 `WITHOUT ROWID` 紧致表；叠加 L1 `memo`（`512 条 / 256 MiB`、核心命名空间钉固、键绑定 `(meta.generation, db_inode, PRAGMA schema_version)`、预压缩 GZip 直出）+ L2 SQLite `screen_snapshots` 跨重启透读 + `Cache-Control: private, max-age=60, stale-while-revalidate=3600` |
| 密钥与鉴权 | 核心 `.env`：`MASSIVE_API_KEY`、`SEC_USER_AGENT`、`TB_AGENT_TOKEN`、`TB_HUMAN_TOKEN`（`TB_OOS_PEEK_POLICY=human_only`）、可选 `FMP_API_KEY`；Sidecar 独立 `sidecar.env`（`chmod 600`）：仅含 `TB_AGENT_TOKEN`、`DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE`、可选 `TB_PRIVATE_HOLDINGS_FILE` 与可选 SMTP/Gmail 配置（`TB_SMTP_HOST`/`PORT`/`USER`/`TB_SMTP_PASSWORD_FILE`/`TB_NOTIFY_TO`） |

## 领域分离、五大观察维度与信号契约

- **五大开源蒸馏观察维度（`backend/app/domain/macro_dimensions.py`）**：严格零 I/O、零未来函数（必带点时截断测试）、缺失保持 `None` 不补零不沿用前值、零买卖指令/个人仓位词，提供：
  1. `classify_collateral_state`：抵押品三态状态机（`state_1_normal_hedge` / `state_2_centripetal` / `state_3_macro_washout` / `unknown`）+ 现金化三信号 + 金银背离；
  2. `compute_vol_term_hysteresis`：`VIX/VIX3M` 连续 2 日 `contango (<0.95)` 滞回门控（`0/2` / `1/2` / `2/2`）；
  3. `evaluate_rmp_vs_qe_and_fed_pivots`：`RMP-vs-QE` 短长端曲线检验 + 收益率曲线定性 + Fed Pivot 3 触发器（`Claims > 240k`、`2s10s < 0`、`SPX < prior swing low`）+ 油稳债跌增长切换 + `USD/JPY 160` 套息监测；
  4. `evaluate_postclose_confirmation`（盘后四栏结构确认：`QQQ/SPY` 领导力、宽基 ETF 大单流、`XL` 板块广度、日/周 `20EMA`）、`classify_breadth_three_state`（真三态广度：`structural_narrowing` 含 `RSP/SPY` 与冷却去重 + `breadth_thrust` + `capitulation_washout` + 中性 `short_term_crowded`）与 `compute_octant_telemetry`（8 维统一 `0–100` 压力环）；
  5. 买方行业/个股自主研究与增量重估（`sector_playbooks` + 双代理 Analyst / 零上下文 Bear-Stress Critic + Core 零 LLM `verify-grounding` + 事件驱动 Delta 重估落库 `pending_review` 供人类一屏二次审核）。
- **Event（事件）vs Strategy（策略）与多策略组合合成器**：
  - **Event** = 风控 / 抄底预警模式（非执行型宏观/结构指引，不输出持仓权重或交易指令）；
  - **Strategy** = 可执行模型（`target_exposure/1`），接入 `domain/portfolio_combiner.py`（`GET /api/strategies/combine`，默认 `equal_weight`，可选 `inverse_vol` / 纯 NumPy `erc` 滚动 Ledoit-Wolf 收缩协方差与 $N_{\text{eff}}$），选定配方可持久化至 `pinned_portfolio_presets` 在 `/radar` 常驻追踪；
  - **Phase 2 ML 兼容性**：未来阶段 2 ML/统计模型严格在外部或隔离边界运行，统一通过 `target_exposure/1` 只读契约接入。

## 目录

```
backend/
  app/
    domain/      纯计算，严格零 I/O、零 adjclose、零全局 RNG、BARE_IF_LIMIT=0（T1）：
                 冻结纯 stdlib 账本模块（v1.0–v1.2）+ numpy/scipy 数值量化（quant_math）、
                 波动周期（regime_stability）、蒙特卡洛（monte_carlo）、strategy-proto-v1.3、
                 多策略组合合成（portfolio_combiner.py）、确定性雷达态势（radar_synthesis.py）、
                 五大开源观察维度与星盘（macro_dimensions.py）及估值档案校验（dossier.py）
    data/        外部公开数据源适配器与全部 SQL（store.py，含 Migration #28 读写接口）
    screens/     只读视图、聚合 BFF（radar.py、research-inbox、strategies/combine）、
                 买方研报与行业框架审核路由（dossier.py，T1）、被动新闻路由（news.py）与 memo.py
    actions/     受控写操作（watchlist.py T1 含 plan+portfolio 同步与技术/批量触发器、pipeline/ 刷新管道）
    cli/         AI-Native 惰性派发控制面 CLI `tb`：--db/--api 双通道、10 语义退出码、
                 两阶段 qualify、tb watchlist {sync-tv,triggers} 与 tb warm
    db.py        线程局部只读连接池、schema_latest.sql 一步建库与存量 MIGRATIONS（#1..#28）
    deps.py      请求依赖：连接池、双密钥鉴权（TB_AGENT_TOKEN / TB_HUMAN_TOKEN）、当前时间
    universe.py  代码中固定的公开基准、36-ETF 与 65 只自定义核心赛道成分股分区
    main.py      应用组装；有前端构建产物时一并托管
  scripts/       命令行入口：导出契约、历史只读导入、数据刷新、写入名单
  tests/         确定性离线单测（含 PIT 截断、10× 未来篡改、BARE_IF_LIMIT=0 与门控回归）
sidecar/         Active DeepSeek Command Harness & Notifier（127.0.0.1:4201，T1）：
  server.py      FastAPI GET 路由 + CSRF 保护 POST /ai/chat（SSE）& /ai/actions/{id}/{confirm,cancel}
  context_pack.py     经 TB_AGENT_TOKEN 聚合只读 BFF，<30k token、pack_hash 与 <untrusted_news_data> 隔离
  holdings_overlay.py Fail-closed 纯百分比私有权重校验器（硬拒美元/净值/成本/账号/股数）
  deepseek_client.py  纯 stdlib 流式/非流式 OpenAI 兼容客户端（支持 tools 与 Fast/Deep 双模）
  notifier.py         100% stdlib SMTP/Gmail 晨报与 24h 去重实时告警推送器（硬隐私脱敏墙）
frontend/
  src/
    api/         schema.d.ts（生成）、client.ts、queries.ts（openapi-fetch 纯只读 Core，0 useMutation）、
                 sidecar.ts（T1：全站唯一允许 POST /ai/* 的受限 Sidecar 客户端 + <200ms 缓存失效）
    readonlyGuard.test.ts  gate_infra 静态门禁（锁死 Core 0 写、0 useMutation、仅 sidecar.ts 调 /ai/*）
    pages/       3 大核心工作台（Market / Radar / Quant；/valuation 重定向至 /radar）
    components/  Obsidian Telemetry 原语（Primitives、TelemetryPlate、AiWorkspaceContext）、
                 全局 Ticker Inspector 抽屉、Copilot 确认卡抽屉与 lightweight-charts v5 / 纯 SVG 动效组件
ops/
  caddy/         单口回环 Caddy 配置模板（Caddyfile.tmpl，T1）
  research/      Loop (b) 编排器与 DeepSeek R&D 代理（gate_infra）
  systemd/       Linux 隔离 systemd 服务与定时器模板（Core / Caddy / Sidecar / Daily Digest / Loop b / Loop a）
  launchd/       macOS 本地定时任务配置
scripts/         门控与运维脚本（land.py、check_bot_pr_guard.py、mode_b_*、scan_agent_issues.py、
                 deploy-linux.sh、install-sidecar-linux.sh T1、sync_private_bridge.py T1）
openapi.json     由后端导出，提交入库，用于漂移检查
tier-map.yaml    机械风险分层（gate_infra 含 ops/research/** 与 frontend/src/readonlyGuard.test.ts；
                 T1 含 sidecar/**、ops/caddy/**、scripts/install-sidecar-linux.sh、frontend/src/api/sidecar.ts 等）
```

依赖方向：`cli/screens/actions → data → domain`（`domain` 严格零 I/O 且不依赖任何其他层；`sidecar/` 仅通过 HTTP `X-TB-Agent-Token` 消费或受控调用 Core 白名单接口，严禁 import `app.data` 写入 SQLite）。

## 运行方式

| 命令 | 用途 |
| --- | --- |
| `make dev` | 开发：后端 8000 端口（自动重载），Vite 5173 端口，`/api` 与 `/ai` 代理到对应本机服务 |
| `make start` | 本地单机使用：构建前端，由 FastAPI 在 `127.0.0.1:4200` 一并托管页面和 Core 接口；未知 `/api/...` 返回 404 |
| `scripts/install-sidecar-linux.sh [--with-caddy] [--with-digest]` | Linux 生产幂等安装 Sidecar（`:4201`）、单口回环 Caddy（`:4200` → Core `:4202` + Sidecar `:4201`）与盘前 Gmail 晨报定时器（详见 [deployment.md](deployment.md)） |
| `uv run --project backend uvicorn sidecar.server:app --host 127.0.0.1 --port 4201` | 本地直接拉起 Active Sidecar（需独立 `sidecar.env` 仅注入 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE` + 可选纯百分比 `TB_PRIVATE_HOLDINGS_FILE`） |
| `uv run --project backend python -m sidecar.notifier --mode morning --dry-run` | 离线/本机预览严格脱敏的中文作战室晨报（`--mode alerts` 执行 24h 去重实时触发检测） |

## 前后端契约与 3-Tab 核心视图约定

1. 后端每个路由声明 Pydantic 返回模型和 `operation_id`；`make api` 同步 `openapi.json` 与 `frontend/src/api/schema.d.ts`；`make check` 校验零漂移。
2. 浏览器前端严格遵守 **Core 零写守卫**：`0 useMutation`、`0 api.(POST|PUT|DELETE|PATCH)`，且除 `frontend/src/api/sidecar.ts`（仅允许 `POST /ai/*`）外全站零非 `GET` `fetch`；所有大板块按激活页签惰性拉取，杜绝启动预取风暴：
   - **Tab 1 · 市场（`/market`）**：8 维宏观遥测星盘 + 宏观周期叙事时间轴 + 流动性拓扑流 + 五大观察维度面板（抵押品三态、`vol_term` 2 日门控、`RMP-vs-QE` & Fed Pivot / 油债 / `USD/JPY 160`、盘后四栏确认）+ `VIX vs RV20 (VRP)` + 36-ETF；二级视图含**解耦可回放 12W RRG**、独立 **`1D/5D` 板块资金流对比面板**与**真三态广度热浪带**。
   - **Tab 2 · 实战雷达（`/radar`，承接退役 `/valuation` 重定向）**：态势裁决与五维告警 + 风控/抄底事件预警 + 48h 催化简报 + 已晋升策略暴露与已钉选组合预设（`pinned_portfolio_presets`）+ `plan + portfolio` 基本面/技术面触发告警 + Loop (b) 研究收件箱 + **AI 待审研报 / 增量重估队列（`pending_review` 一屏审核）**。
   - **Tab 3 · 量化验证（`/quant`）**：三层渐进披露界面（人话体检结论卡 → 单主角活图含真实可交互蒙特卡洛路径与无落库预览 → 折叠专家统计审计、3-Swimlane、多策略组合合成器、账本徽章抽屉与事件预警二级页签）。
   - **全局 Ticker Inspector 抽屉**：任意页面 `⌘K`、点击代码或访问 `/valuation/:symbol` 拉起，集 5 年估值河流、近 4 季财务质检、基本面/技术面触发器、`sector_playbooks` 与 AI 买方研报/增量重估审核台于一体。

## 接口约定

- **Core 只读 BFF（`:4202` / 经 Caddy `:4200`，零写鉴权）**：`GET /api/screens/{market,macro-charts,volatility,breadth,sectors,sector,valuation,quick-fact/{sym},search-index,radar,research-inbox}`、`GET /api/strategies/combine`、`GET /api/news/briefs`、`GET /api/watchlist/triggers`、`GET /api/valuation/dossiers*`（含 `GET /api/valuation/dossiers/pending`）、`GET /api/research/playbooks`、`GET /api/simulations*`，统一走 L1 `memo` + L2 `screen_snapshots` + `ETag` + `Cache-Control: private, max-age=60, stale-while-revalidate=3600`。
- **Core 受控写与被动推送**：
  - `TB_AGENT_TOKEN`：`PUT /api/watchlist/sync`（`extra="forbid"`，仅 `plan`/`portfolio`/`prune`）、`POST /api/watchlist/triggers`、`PATCH /api/watchlist/triggers/{trigger_id}`、`DELETE /api/watchlist/triggers/{trigger_id}`、`POST /api/watchlist/triggers/batch`（最多 30 条事务批量写入）、`POST /api/news/briefs`（长度/HTML/`https://`/禁词/隐私 `422` 门禁、`dedup_hash` 幂等）、`POST /api/news/metrics`（`NEWS_*` 前缀、拒绝历史回填）、`POST /api/data/*`、Dev `explore`/`qualify`/`simulate --save`、`PUT /api/valuation/dossiers/{symbol}`（支持 `submit_as_pending=true` 落库 `pending_review`，仍强制 `verify-grounding` 零幻觉门禁）、`POST /api/valuation/dossiers/{symbol}/decide`（`approve`/`reject`/`ignore`）、`PUT/POST /api/research/playbooks/{sector_key}[/decide]`；每次写提交原子递增 `meta.generation` 失效读缓存。
  - `TB_HUMAN_TOKEN`（`human_only` 下独占，硬拒绝 `TB_AGENT_TOKEN` 与废弃 `TB_WRITE_TOKEN`）：OOS 揭封（`promote-check`）、事件 `publish` 与策略 `promote`。
- **Sidecar 接口（`:4201`，经 Caddy `:4200/ai/*` 同源无缓冲代理）**：
  - **只读 GET**：`GET /ai/health`、`GET /ai/morning-brief`（按 Core `meta.generation` 缓存，命中 `<50ms`）、`GET /ai/synthesize`（向后兼容只读 SSE）、`GET /ai/research-inbox`、`GET /ai/jobs/{id}`（后台长耗时 Dev 核验/买方研究任务状态）；
  - **CSRF/Origin 保护 POST（仅限 `frontend/src/api/sidecar.ts`）**：`POST /ai/chat`（带结构化 UI 上下文、Ring 0 工具轨迹、富卡片与 Ring 1 Action Proposal 的 SSE 流）、`POST /ai/actions/{id}/confirm`（校验 `confirm_nonce` → 代理执行白名单 Core API → 返回 `new_generation` 与 `invalidate_scopes`）、`POST /ai/actions/{id}/cancel`。

## 共享数据、Migration #28 与缓存优化

- **公共行情与事实表**：`instruments`、`daily_bars`（`WITHOUT ROWID`）、`splits`、`series_points`（保留 Migration #27 `NEWS_*` `BEFORE UPDATE`/`BEFORE DELETE` 防修订触发器保护 `>2d` 历史点位）、`dividends` + `dividend_coverage`、`financial_facts`（`WITHOUT ROWID` + `financial_concepts(concept_id)`）、`edgar_submissions`、`etf_holdings`、`flow_snapshots`（65 只自定义赛道成分股晋升核心日刷）、`cot_snapshots`、`dataset_freshness`（含 `'news'` 组）、`screen_snapshots`（预压缩持久化快照）与 `news_briefs`（`dedup_hash UNIQUE`、90 天 TTL）。
- **Migration #28（`user_version = 28`，与 `schema_latest.sql` 100% 逐表等价，零改动冻结账本与 `NEWS_*` 触发器）**：
  1. **`watchlist_triggers` 扩展技术指标**：安全重建并保留存量行，`metric` CHECK 扩展为 `'price', 'pe_pct_5y', 'ev_sales', 'pb_now', 'eps_rev_90d', 'days_to_earnings', 'ma200_pct', 'dd_52w_pct', 'ret_1d_pct'`；
  2. **`pinned_portfolio_presets`**：`preset_key PK, strategy_ids_json (json_valid), weighting ('equal_weight'|'inverse_vol'|'erc'), rebalance ('monthly'|'weekly'), cov_window (60..504), actor, updated_at`；
  3. **`sector_playbooks`**：`sector_key PK, title, primary_multiple, secondary_drivers_json (json_valid), peer_symbols_json (json_valid), thesis_md, three_proofs_json (json_valid), status ('pending_review'|'active'|'archived'), version, actor, updated_at`；
  4. **`valuation_dossiers` 增量重估与审核扩展**：安全重建保留存量行与部分唯一索引（仅约束 `WHERE status = 'active'`），扩展 `status IN ('pending_review', 'active', 'superseded', 'archived', 'rejected')`，并新增可空列 `delta_summary_json`、`critic_json`、`trigger_reason`、`reviewed_at`、`review_note`。
- **验证账本表**：`events` / `event_trials`、`strategies` / `strategy_trials`（4 触发器不可篡改 SHA-256 哈希链，支持 `v1.0..v1.3`）、`screening_audit`、`simulation_runs`。
- **连接池与两级缓存**：线程局部只读 SQLite 连接池（`query_only=ON`、`1 GiB` `mmap`、`synchronous=NORMAL`）+ L1 进程内 `memo`（`512 条 / 256 MiB`、核心屏幕钉固、按 `(meta.generation, db_inode, PRAGMA schema_version)` 校验、缓存原始 JSON 与预压缩 GZip）+ L2 SQLite `screen_snapshots` 跨重启透读。

## 运行与可迁移性

生产方案为常开轻量 Linux 云主机（Ubuntu 24.04 LTS、`2 vCPU / 8 GB RAM + 2 GB swap`，详见 [部署](deployment.md)），Caddy (`:4200`)、Core (`:4202`) 与 Sidecar (`:4201`) 均仅监听本机回环：

- 数据库访问集中在 `data/store.py`，读查询优先走索引右边缘查找、批量加载与 `memo` / `screen_snapshots` 缓存，严禁 N+1 查询。
- 处理 Core HTTP 请求时不读写额外本机文件（SQLite 除外）；密钥与鉴权令牌严格隔离于各自 `chmod 600` 环境文件。
- 所有服务模板与 CI 统一注入 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`，保障 BLAS 归约确定性与内存边界。

## 算法版本

所有可能调整参数的算法与验证协议（风险阈值、RRG、规则信号、动量/选股、事件协议 `v2.1`、策略协议 `strategy-proto-v1.0`～`v1.3`、组合合成器 `portfolio_combiner`、雷达态势 `radar_synthesis` 与五大开源观察维度 `macro_dimensions`）在模块内声明版本号与默认参数；改动即升级版本号并同步更新标准答案、PIT 截断测试与哈希连续性回归测试。
