# 架构（v7.0 · Dual-Plane Core + Isolated Sidecar AI Desk）

跨模块的技术约定。各模块自己的接口、表和计算规则写在 `docs/modules/` 对应文档里。参考依据见 [设计参考](design-references.md)。

## 双平面物理隔离架构

TradingBoard v7.0 在进程、凭据与写权限上彻底拆分为两个独立平面（均默认仅绑定本机回环）：

| 平面 | 进程与端口 | 凭据与读写权限 | 硬边界 |
| --- | --- | --- | --- |
| **平面 1 · 确定性量化核心（Core）** | `uvicorn app.main:app`（`127.0.0.1:4200`） | 读写单一 SQLite `data/tradingboard.sqlite`；双密钥鉴权 `TB_AGENT_TOKEN`（读/刷新/推送/Dev 试算）vs `TB_HUMAN_TOKEN`（独占 OOS 揭封/`publish`/`promote`，`TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed） | **`0 LLM`**、**`0 个人持仓`**（拒收股数/成本/净值/账号）、**`0 useMutation` Web UI**、**`0 内置新闻爬虫`** |
| **平面 2 · 隔离 Sidecar AI Desk** | `uvicorn sidecar.server:app`（`127.0.0.1:4201`，复用 `backend/.venv` 零新增依赖） | **仅持** `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`（或 `DEEPSEEK_KEY_FILE`）+ 可选只读纯百分比 `TB_PRIVATE_HOLDINGS_FILE` | **硬忽略/拒绝 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与任何 SQLite 直接写盘**；全接口 **GET-only / GET SSE**；外部新闻包裹 `<untrusted_news_data>` 并强制输出 `tb_data_hash` |

外部私有工作站经由通用单向同步桥 [`scripts/sync_private_bridge.py`](../scripts/sync_private_bridge.py) 与两平面单向对接：券商快照在本地剥离全部美元/净值/成本/账号/股数后仅输出纯百分比 `holdings_weights.json` 给 Sidecar `:4201`；TradingView `plan`/`portfolio` 导出清单与本地 GrokBot 催化简报/日频指标经 `TB_AGENT_TOKEN` 推送至 Core `:4200` 被动接口。

## 技术栈

| 层 | 选择 |
| --- | --- |
| 量化核心后端（`:4200`） | Python 3.12（uv 管理）、FastAPI、Pydantic v2、标准库 `sqlite3`、httpx、PyPI `numpy>=2.2` + `scipy>=1.15`（数值量化、协方差/PCA、因果 GARCH、向量化蒙特卡洛、多策略组合合成器 `portfolio_combiner`、确定性雷达态势 `radar_synthesis` 与 `strategy-proto-v1.3` 50× 向量化验证引擎；既有 `v1.0`/`v1.1`/`v1.2` 账本耦合纯 stdlib 模块维持冻结以保 SHA-256 哈希链逐字节连续；systemd 与 CI 统一单线程 BLAS `OPENBLAS/OMP/MKL_NUM_THREADS=1`） |
| 隔离 AI Desk（`:4201`） | 独立 ASGI 服务 `sidecar/`：纯标准库 `urllib` OpenAI 兼容流式客户端（`DEEPSEEK_API_BASE`、`DEEPSEEK_FAST_MODEL=deepseek-chat`、`DEEPSEEK_DEEP_MODEL=deepseek-reasoner`，可经环境变量无代码切换 DeepSeek V4）、`<30k` token 1-shot 上下文包（`pack_hash` + `<untrusted_news_data>` 隔离）与 fail-closed 纯百分比 `holdings_overlay`；核心 `:4200` 永不调用 LLM |
| 外部数据与被动推送 | 零付费 FMP 公开管道：Massive、Yahoo v8（含 `events=div,split` 分红事实）、FRED、CBOE、CFTC、SEC EDGAR（含 `40-F`）、长桥命令行 `longbridge`（65 只自定义赛道成分股纳入核心日频 `flow_snapshots` 预算），详见 [data](modules/data.md)；**零内置新闻/社交爬虫**，仅暴露 `TB_AGENT_TOKEN` 门控被动推送接口 `PUT /api/watchlist/sync`、`POST /api/news/briefs`、`POST /api/news/metrics`（Day-0 T+1 PIT `NEWS_*`） |
| 定时任务与四层隔离 | 生产为单台 Linux `systemd` 轻量云主机（Ubuntu 24.04 LTS，`2 vCPU / 8 GB RAM + 2 GB swap`），按 CST 错峰四层隔离运行 Core、Sidecar、Loop (b) 与 `tb-agent` Loop (a)（详见 [deployment.md](deployment.md)）；本机兼容 macOS `launchd` |
| 前端 | Vite、React 19、TypeScript 5.9、TanStack Query、React Router、Tailwind CSS；**Refined High-Legibility Obsidian Dark** 暗色单主题（`≥12px` 排版底线、`0 useMutation` / `0 POST` 纯只读，Sidecar 综合亦采用 `GET` + `EventSource` SSE）；与 TradingView 明确互补（TV 负责手画线/盘中盯盘与 `plan+portfolio` 清单整理，TB 负责量化聚合/估值事实/统计证伪） |
| 图表 | **统一单图表引擎暗色可视化**：全站时序、`VIX vs RV20 (VRP)`、3 窗格 Tearsheet、广度极端色带与 1990–2026 事件标点图统一采用 `lightweight-charts` v5（`minBarSpacing=0.05`、`TimeRange` 同步对齐）；仅 RRG 象限保留极简专用 SVG |
| 契约 | FastAPI 导出 `openapi.json` → `openapi-typescript` 生成前端类型 → `openapi-fetch` 统一调用（前端不绕过契约手写重复类型） |
| 存储与 100× 缓存 | 单个 SQLite 文件 `data/tradingboard.sqlite`（Migration #27 `user_version = 27`，不入库）：WAL + `synchronous=NORMAL`、线程局部只读连接池（`query_only=ON`、`1 GiB` `mmap`）与 `WITHOUT ROWID` 紧致表；叠加 **`screen_snapshots`** 预压缩持久化快照表 + 扩容 `memo` 内存缓存（`512 条 / 256 MiB`、核心命名空间钉固、键仅绑定 `(meta.generation, db_inode, PRAGMA data_version)` 剔除 `wal_size`/`mtime_ns` 伪失效、预压缩 GZip 直出与 `Cache-Control: private, max-age=60, stale-while-revalidate=3600`） |
| 密钥与鉴权 | 核心 `.env`：`MASSIVE_API_KEY`、`SEC_USER_AGENT`、`TB_AGENT_TOKEN`、`TB_HUMAN_TOKEN`（`TB_OOS_PEEK_POLICY=human_only`）、可选 `FMP_API_KEY`；Sidecar 独立 `sidecar.env`（`chmod 600`）：仅含 `TB_AGENT_TOKEN`、`DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE`、可选 `TB_PRIVATE_HOLDINGS_FILE` |

## 领域分离与信号契约

- **Event（事件）= 风控 / 抄底预警模式（Risk / Bottom-Fishing Warning Pattern）**：非执行型宏观/结构指引，展示于 `/radar` Layer 1（态势裁决与预警横幅）和 `/quant` 二级页签，不生成持仓权重或交易指令。
- **Strategy（策略）= 可执行模型（Executable Model，`target_exposure/1`）**：输出 `[0, 1]` 归一化暴露与分腿权重。v7.0 新增 **`domain/portfolio_combiner.py`** 与 **`GET /api/strategies/combine`**，在共同交易日上对 2–5 个策略执行严格因果合成（权值仅使用 `<= t` 收益并作用于 `t + 1`，**默认 `equal_weight`**，可选 `inverse_vol` 与纯 NumPy `erc` 滚动 Ledoit-Wolf 收缩协方差，输出 `combined_metrics`、`risk_contributions_pct`、`correlation_matrix`、$N_{\text{eff}}$ / 分散化比率及 `combined_target_exposure` / `combined_symbol_weights`）。
- **Phase 2 ML 兼容性**：未来阶段 2 ML/统计模型严格在外部或隔离边界运行，统一通过 **`target_exposure/1`** 只读契约接入 TradingBoard 的回测、蒙特卡洛与组合合成体系，不污染确定性量化核心。

## 目录

```
backend/
  app/
    domain/      纯计算，严格零 I/O、零 adjclose、零全局 RNG、BARE_IF_LIMIT=0：
                 冻结纯 stdlib 账本模块（v1.0–v1.2）+ numpy/scipy 数值量化（quant_math）、
                 波动周期（regime_stability）、蒙特卡洛（monte_carlo）、strategy-proto-v1.3、
                 多策略组合合成（portfolio_combiner.py）与确定性雷达态势（radar_synthesis.py）
    data/        外部公开数据源适配器（已清除废弃新闻死解析器）与全部 SQL（store.py）
    screens/     读视图、事件/策略/档案/模拟/聚合 BFF（radar.py、research-inbox、strategies/combine）、
                 双通道被动新闻路由（news.py）与 100× 内存+快照缓存层（memo.py）
    actions/     受控写操作（watchlist.py 含 plan+portfolio 同步与触发器、actions/pipeline/ 统一刷新管道）
    cli/         AI-Native 惰性派发控制面 CLI `tb`：--db/--api 双通道、10 语义退出码、
                 两阶段 qualify、tb watchlist sync-tv 与 tb warm（持久化 screen_snapshots）
    db.py        线程局部只读连接池、schema_latest.sql 一步建库与存量 MIGRATIONS（#1..#27）
    deps.py      请求依赖：连接池、双密钥鉴权（TB_AGENT_TOKEN / TB_HUMAN_TOKEN）、当前时间
    universe.py  代码中固定的公开基准、36-ETF 与 65 只自定义核心赛道成分股分区
    main.py      应用组装；有前端构建产物时一并托管
  scripts/       命令行入口：导出契约、历史只读导入、数据刷新、写入名单
  tests/         确定性离线单测（含 PIT 截断、10× 未来篡改、BARE_IF_LIMIT=0 与门控回归）
sidecar/         物理隔离 DeepSeek AI Desk（127.0.0.1:4201，T1 保护）：
  server.py      FastAPI GET-only 路由（/ai/health、/ai/morning-brief、/ai/synthesize SSE、/ai/research-inbox）
  context_pack.py     经 TB_AGENT_TOKEN 聚合只读 BFF，<30k token、pack_hash 与 <untrusted_news_data> 隔离
  holdings_overlay.py Fail-closed 纯百分比私有权重校验器（硬拒美元/净值/成本/账号/股数）
  deepseek_client.py  纯 stdlib 流式/非流式 OpenAI 兼容客户端（可配置 Base URL 与 Fast/Deep 模型）
frontend/
  src/
    api/         schema.d.ts（生成）、client.ts、queries.ts（统一 openapi-fetch 纯只读，0 useMutation）
    pages/       4 大 `/max` 极简只读工作台（Market / Valuation 0-tab 3-question / Radar 3-layer / Quant 3-swimlane）
    components/  统一 lightweight-charts v5 暗色图表与 Sidecar GET/SSE 只读抽屉组件
ops/
  research/      Loop (b) 编排器（loop_b_runner.py）与 DeepSeek R&D 代理（deepseek_research_agent.py，gate_infra）
  systemd/       Linux 四层隔离 systemd 服务与零碰撞 CST 定时器模板（Core / Sidecar / Loop b / Loop a）
  launchd/       macOS 本地定时任务配置
scripts/         门控与运维脚本（land.py、check_bot_pr_guard.py、mode_b_worker.py、mode_b_runner.sh、
                 scan_agent_issues.py、deploy-linux.sh、sync_private_bridge.py）
openapi.json     由后端导出，提交入库，用于漂移检查
tier-map.yaml    机械风险分层（gate_infra 含 ops/research/**；T1 含 sidecar/**、sync_private_bridge.py、screens/news.py 等）
```

依赖方向：`cli/screens/actions → data → domain`（`domain` 严格零 I/O 且不依赖任何其他层；`sidecar/` 仅通过 HTTP `X-TB-Agent-Token` 消费 Core `:4200` 只读 BFF，严禁 import `app.data` 写入 SQLite）。

## 运行方式

| 命令 | 用途 |
| --- | --- |
| `make dev` | 开发：后端 8000 端口（自动重载），Vite 5173 端口，`/api` 代理到后端 |
| `make start` | 日常使用：构建前端，由 FastAPI 在 `127.0.0.1:4200` 一并托管页面和接口；页面路由回退到 `index.html`，未知的 `/api/...` 仍返回 404 |
| `uv run --project backend uvicorn sidecar.server:app --host 127.0.0.1 --port 4201` | 可选启动物理隔离 Sidecar AI Desk（需独立 `sidecar.env` 仅注入 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE` + 可选 `TB_PRIVATE_HOLDINGS_FILE`） |
| `make serve-install` | macOS launchd 常驻 `:4200`，日志在 `data/logs/server.log`；Linux 生产请使用 `ops/systemd/` 四层模板（见 [deployment.md](deployment.md)） |

## 前后端契约与 4 工作台 `/max` 视图约定

1. 后端每个路由声明 Pydantic 返回模型和 `operation_id`；`make api` 同步 `openapi.json` 与 `frontend/src/api/schema.d.ts`；`make check` 校验零漂移。
2. 前端永久保持 `0 useMutation` / `0 POST`（含 Sidecar SSE 仅使用 `GET /ai/synthesize`），按激活页签惰性拉取，杜绝启动期多路由预取风暴：
   - **Market（`/market`）**：`VIX vs RV20 (VRP)` 主图 + 11 锚点条 + PCA 一句话裁决 + `SPY/QQQ` 结构；Sectors `1M vs 3M + 大单资金流` 主舞台 + Breadth 极端状态色带。
   - **Valuation（`/valuation`）**：严格限定 `plan + portfolio`（`portfolio > plan`），单页 **0-Tab 三问工作纸**（质量体检 / 5 年估值带与价格河流 / 触发器、催化简报与接地 `dossier/1`）。
   - **Radar（`/radar`）**：**三层作战台**（Layer 1 确定性态势 + 风控/抄底事件预警横幅 + 宏观催化 + Sidecar 晨间简报/SSE；Layer 2 已晋升可执行暴露与合成信号；Layer 3 `plan + portfolio` 触发告警与 Loop (b) 研究收件箱）。
   - **Quant（`/quant`）**：**三泳道流水线** + **多策略组合合成器（默认等权，可选 Inv-Vol/ERC）** + 顶栏**账本徽章抽屉** + 事件预警模式二级页签。

## 接口约定

- **核心只读 BFF（`:4200`，零写鉴权）**：`GET /api/screens/{market,macro-charts,volatility,breadth,sectors,sector,valuation,quick-fact/{sym},search-index,radar,research-inbox}`、`GET /api/strategies/combine`、`GET /api/news/briefs`、`GET /api/watchlist/triggers`、`GET /api/valuation/dossiers*`、`GET /api/simulations*`，统一走 `memo` 内存缓存 + `screen_snapshots` 持久化快照 + `ETag` + `Cache-Control: private, max-age=60, stale-while-revalidate=3600`。
- **受控写与被动推送（`:4200`）**：
  - `TB_AGENT_TOKEN`：`PUT /api/watchlist/sync`（`extra="forbid"`，仅 `plan`/`portfolio`/`prune`）、`POST/DELETE /api/watchlist/triggers`、`POST /api/news/briefs`（长度/HTML/`https://`/禁词/隐私 `422` 门禁、`dedup_hash` 幂等）、`POST /api/news/metrics`（`NEWS_*` 前缀、拒绝 `obs_date < today_ny - 2d` 回填）、`POST /api/data/*`、Dev `explore`/`qualify`/`simulate --save`/`dossier put`；每次写提交原子递增 `meta.generation` 失效读缓存。
  - `TB_HUMAN_TOKEN`（`human_only` 下独占，硬拒绝 `TB_AGENT_TOKEN` 与废弃 `TB_WRITE_TOKEN`）：OOS 揭封（`promote-check`）、事件 `publish` 与策略 `promote`。
- **Sidecar 只读接口（`:4201`，GET-only）**：`GET /ai/health`、`GET /ai/morning-brief`（按 Core `meta.generation` 缓存，命中 `<50ms`）、`GET /ai/synthesize`（`text/event-stream` SSE，带 `tb_data_hash`）、`GET /ai/research-inbox`（只读 `TB_RESEARCH_INBOX_DIR`）。

## 共享数据、Migration #27 与缓存优化

- **公共行情与事实表**：`instruments`、`daily_bars`（`WITHOUT ROWID`）、`splits`、`series_points`（Migration #27 新增 `NEWS_*` `BEFORE UPDATE`/`BEFORE DELETE` 防修订触发器，保护 `>2d` 历史点位）、`dividends` + `dividend_coverage`、`financial_facts`（`WITHOUT ROWID` + `financial_concepts(concept_id)`）、`edgar_submissions`、`etf_holdings`、`flow_snapshots`（65 只自定义赛道成分股晋升核心日刷）、`cot_snapshots`、`dataset_freshness`（含 `'news'` 组）。
- **观察池、催化简报与持久快照（Migration #27，`user_version = 27`，与 `schema_latest.sql` 逐表等价）**：
  - `screen_snapshots(key PK, generation, session_day, etag, content_type, gzip_blob, updated_at)`：由 `tb warm`（每日刷新及 `scripts/deploy-linux.sh` 重启探活后自动执行）与屏幕读路径透写，服务重启后零冷启动；
  - `watchlist`：`list CHECK IN ('index', 'plan', 'portfolio', 'watch')`（`portfolio > plan`，兼容历史 `'watch'` 回退，零持仓/成本字段）+ `watchlist_triggers`；
  - `news_briefs`：结构化催化简报表（`dedup_hash UNIQUE`、90 天 TTL、多维索引）。
- **验证账本与估值档案表**：`events` / `event_trials`、`strategies` / `strategy_trials`（4 触发器不可篡改 SHA-256 哈希链，支持 `v1.0..v1.3`）、`screening_audit`、`simulation_runs`、`valuation_dossiers`（`dossier/1` + 零 LLM `verify-grounding`）。
- **连接池与两级缓存**：线程局部只读 SQLite 连接池（`query_only=ON`、`1 GiB` `mmap`、`synchronous=NORMAL`）+ L1 进程内 `memo`（`512 条 / 256 MiB`、核心屏幕钉固、按 `(meta.generation, db_inode, PRAGMA schema_version)` 校验、缓存原始 JSON 与预压缩 GZip）+ L2 SQLite `screen_snapshots` 跨重启透读。

## 运行与可迁移性

生产方案为常开轻量 Linux 云主机（Ubuntu 24.04 LTS、`2 vCPU / 8 GB RAM + 2 GB swap`，详见 [部署](deployment.md)），Core `:4200` 与 Sidecar `:4201` 均仅监听本机回环：

- 数据库访问集中在 `data/store.py`，读查询优先走索引右边缘查找、批量加载与 `memo` / `screen_snapshots` 缓存，严禁 N+1 查询。
- 处理 Core `:4200` HTTP 请求时不读写额外本机文件（SQLite 除外）；密钥与鉴权令牌只从各自隔离的环境变量文件读取。
- 所有服务模板与 CI 统一注入 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`，保障 BLAS 归约确定性与内存边界。

## 算法版本

所有可能调整参数的算法与验证协议（风险阈值、RRG、规则信号、动量/选股、事件协议 `v2.1`、策略协议 `strategy-proto-v1.0`～`v1.3`、组合合成器 `portfolio_combiner` 与雷达态势 `radar_synthesis`）在模块内声明版本号与默认参数；改动即升级版本号并同步更新标准答案、PIT 截断测试与哈希连续性回归测试。
