# 架构

跨模块的技术约定。各模块自己的接口、表和计算规则写在 `docs/modules/` 对应文档里。参考依据见 [设计参考](design-references.md)。

## 技术栈

| 层 | 选择 |
| --- | --- |
| 后端 | Python 3.12（uv 管理）、FastAPI、Pydantic v2、标准库 `sqlite3`、httpx、PyPI `numpy>=2.2` + `scipy>=1.15`（数值量化、协方差/PCA、因果 GARCH、向量化蒙特卡洛含代表路径与 TUW 直方图、非账本横截面向量化与 v6.1 持久化入账的 `strategy-proto-v1.3` 50× 向量化验证引擎；既有 `v1.0`/`v1.1`/`v1.2` 账本耦合纯 stdlib 模块维持冻结以保 SHA-256 哈希链逐字节连续；systemd 与 CI 统一单线程 BLAS `OPENBLAS/OMP/MKL_NUM_THREADS=1`） |
| AI / Agent 分层 | 后端永不无人值守调用 LLM、不内置聊天；所有研究与判断由物理隔离的外部 Agent 工作区经由 AI-Native `tb` CLI / HTTP JSON API 控制面驱动 |
| 外部数据 | 零付费 FMP 公开管道：Massive、Yahoo v8（含 `events=div,split` 分红事实）、FRED、CBOE、CFTC、SEC EDGAR（含 `40-F`）、长桥命令行 `longbridge`（OAuth 登录由其本机保存），详见 [data](modules/data.md) |
| 定时任务 | 生产为 Linux `systemd` 定时器（`2 vCPU / 8 GB RAM` 轻量云主机），本机兼容 macOS `launchd` |
| 前端 | Vite、React 19、TypeScript 5.9（openapi-typescript 依赖 TypeScript 5 编译器 API）、TanStack Query、React Router、Tailwind CSS；**Refined High-Legibility Obsidian Dark** 暗色单主题（无浅色切换、`≥12px` 排版底线、4 级明度层级、`0 useMutation` 纯只读） |
| 图表 | **统一单图表引擎暗色可视化**：全站时序、3 窗格 Tearsheet、广度与 1990–2026 事件标点图统一采用 `lightweight-charts` v5（`minBarSpacing=0.05` 防长区间裁切、`TimeRange` 同步对齐）；仅 RRG 象限保留极简专用 SVG |
| 契约 | FastAPI 导出 `openapi.json` → `openapi-typescript` 生成前端类型 → `openapi-fetch` 统一调用（前端不绕过契约手写重复类型） |
| 存储 | 单个 SQLite 文件 `data/tradingboard.sqlite`（不入库）：WAL 模式 + `synchronous=NORMAL`、线程局部只读连接池（`query_only=ON`、`1 GiB` `mmap`、保留 128 MiB 页缓存）与 `WITHOUT ROWID` 紧致表（`financial_facts` 归一 `financial_concepts(concept_id)`、`daily_bars`） |
| 密钥与鉴权 | `.env`（不入库）：`MASSIVE_API_KEY`（免费行情，可选）、`SEC_USER_AGENT`（SEC EDGAR 标识）、`TB_AGENT_TOKEN` / `TB_HUMAN_TOKEN`（双密钥物理隔离，`TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed）、可选 `FMP_API_KEY`（仅显式历史回补）；长桥登录由 `longbridge auth login` 保存在本机 |

## 目录

```
backend/
  app/
    domain/      纯计算，严格零 I/O、零 adjclose、零全局 RNG、BARE_IF_LIMIT=0：冻结纯 stdlib 账本模块（v1.0–v1.2）+ numpy/scipy 数值量化（quant_math）、波动周期稳定性（regime_stability）、蒙特卡洛（monte_carlo）、横截面向量化与 strategy-proto-v1.3 向量化验证路径
    data/        外部公开数据源适配器与全部 SQL（store.py）
    screens/     读视图与事件/策略/档案/模拟/聚合 BFF（含 `radar.py` 提供 `/api/screens/radar` 与 `/api/screens/search-index`）
    actions/     受控写操作（观察池、`actions/pipeline/` 统一数据刷新管道等，统一受双密钥鉴权约束）
    cli/         AI-Native 惰性派发控制面 CLI `tb`（亦可 `python -m app.cli`）：支持 `--db`/`--api` 双通道、结构化 JSON/错误信封、10 语义退出码与两阶段 `qualify`（含 `--audit-screening` / `--batch`），见 modules/cli.md
    db.py        连接、线程局部只读连接池、schema.sql 一步建库与存量 MIGRATIONS
    deps.py      请求依赖：连接池、双密钥鉴权（TB_AGENT_TOKEN / TB_HUMAN_TOKEN）、当前时间
    universe.py  代码中固定的公开基准与 36-ETF/板块名单分区
    main.py      应用组装；有前端构建产物时一并托管
  scripts/       命令行入口：导出契约、历史只读导入、数据刷新、写入名单
  tests/
    fixtures/    K 线样本、算法标准答案与 CLI 契约夹具
frontend/
  src/
    api/         schema.d.ts（生成）、client.ts、queries.ts（统一 openapi-fetch 纯只读查询，0 useMutation，useGenerationSync 谓词失效）
    pages/       4 大纯只读核心工作台（市场 / 估值事实 / 实战雷达 / 量化验证）
    components/  统一 lightweight-charts v5 暗色图表与高可读只读组件
ops/systemd/     Linux 生产 systemd 服务与定时器模板（含单线程 BLAS 与 Mode B PR Worker 模板）
ops/launchd/     macOS 本地定时任务配置
scripts/         门控与运维脚本（land.py、check_bot_pr_guard.py、mode_b_worker.py、deploy-linux.sh）
openapi.json     由后端导出，提交入库，用于漂移检查
```

依赖方向：`cli/screens/actions → data → domain`（`domain` 严格零 I/O 且不依赖任何其他层；`v1.0`–`v1.2` 账本耦合模块保持纯 stdlib 冻结，数值计算、非账本横截面循环与 `strategy-proto-v1.3` 授权使用 `numpy` / `scipy` 并禁止全局 RNG）。

## 运行方式

| 命令 | 用途 |
| --- | --- |
| `make dev` | 开发：后端 8000 端口（自动重载），Vite 5173 端口，`/api` 代理到后端 |
| `make start` | 日常使用：构建前端，由 FastAPI 在 `127.0.0.1:4200` 一并托管页面和接口；页面路由回退到 `index.html`，未知的 `/api/...` 仍返回 404 |
| `make serve-install` | 同 `make start`，但交给 launchd 常驻：登录后自动启动，进程退出后 10 秒内重启，日志在 `data/logs/server.log`。运行的是当前检出的代码，切换分支或拉取后执行 `make serve-restart`。常驻期间不要再运行 `make start`，两者都占用 4200 端口 |

两种方式都从仓库根目录的 `.env` 读取环境变量。

## 前后端契约

1. 后端每个路由声明 Pydantic 返回模型和 `operation_id`。
2. `make api`：导出 `openapi.json`，再用 `openapi-typescript` 生成 `frontend/src/api/schema.d.ts`。
3. 前端为 100% 纯只读可视化终端（`0 useMutation`），全部只读接口统一经 `openapi-fetch` + `api/queries.ts` 调用，类型全部来自生成文件；所有写操作统一由外部 Agent 或终端经 `tb` CLI / HTTP API 执行。
4. `make check` 重新生成一份契约与工作区比对，不一致即失败；后端单测与 CI 统一采用 `pytest-xdist --dist loadscope` 并行执行 + 串行 `perf_gate`。

## 接口约定

- **读取**：坚持“一页一读接口”（`GET /api/screens/<页面>`，如 `market`、`valuation`、`radar`、`quick-fact/{sym}`、`search-index`），按激活页签惰性拉取，杜绝启动期多路由预取风暴；多页共用的计算在后端函数与 `memo` 缓存层共享。
- **写入**：放在资源接口上（如 `POST /api/watchlist`、`POST /api/strategies/trials`），受 `TB_AGENT_TOKEN` / `TB_HUMAN_TOKEN` 权限分级控制，且每次写提交原子递增 `meta.generation` 触发读缓存失效。
- 每个路由都声明 Pydantic 返回模型；前端需要分支处理的枚举用 `Literal`。
- 返回内容只含业务字段（名称、数值、日期、来源、限制）；不暴露内部路径、SQL 细节或堆栈。

## 共享数据与存储优化

- **公共行情与事实表**：`instruments`、`daily_bars`（`WITHOUT ROWID` 紧致聚簇）、`splits`（Migration #26 显式拆股记录）、`series_points`、`dividends` + `dividend_coverage`、`financial_facts`（Migration #25 起采用 `WITHOUT ROWID` + `financial_concepts(concept_id)` 整型归约，板块冷启动走单次主键批量扫描）、`edgar_submissions`、`etf_holdings`、`flow_snapshots`、`cot_snapshots`、`dataset_freshness` 归 [data](modules/data.md) 模块所有，其余模块只读。周线、均线、广度与指标按需计算并经按 Key 细粒度 `memo` 缓存（覆盖 `screen_radar`、`search_index`、`valuation:facts` 等），不另存冗余副本。
- **验证账本与估值档案表**：`events` / `event_trials`、`strategies` / `strategy_trials`（均含 4 触发器不可篡改 SHA-256 哈希链，Migration #26 正式支持 `strategy-proto-v1.3` 持久化）、`screening_audit`（Migration #26 Stage-1 预筛审计追踪）、`simulation_runs`、`valuation_dossiers`（`dossier/1` 按版本只增不改，经零 LLM `verify-grounding` 强校验）均存于本地 gitignored 运行库 `data/tradingboard.sqlite`。个人持仓、券商快照与交易计划严格留在物理隔离的外部私有工作区，绝不进入本仓或本库。
- **连接池与迁移**：表结构演进写入 `db.py` `MIGRATIONS` 并按 `PRAGMA user_version` 依次升级；全新与测试数据库直接由 `schema.sql` 一步初始化至最新 `user_version`。读路径通过按路径索引的**线程局部只读 SQLite 连接池**（`query_only=ON`、`mmap_size=1 GiB`、`synchronous=NORMAL`、定时 `PRAGMA optimize`）复用页缓存，避免逐请求重建连接开销；写路径使用独立事务连接（`check_same_thread=False`）。

## 运行与可迁移性

生产方案为常开轻量 Linux 云主机（Ubuntu 24.04 LTS、`2 vCPU / 8 GB RAM`，详见 [部署](deployment.md)），仅监听回环 `127.0.0.1:4200`，保持单文件 SQLite 简洁可迁移与低资源占用：

- 数据库访问集中在 `data/store.py`，读查询优先走索引右边缘查找与批量加载，严禁 N+1 查询。
- 定时任务写成普通函数，由命令、Linux `systemd` 或 macOS `launchd` 调用。
- 处理 HTTP 请求时不读写额外本机文件（SQLite 数据库除外）；密钥与鉴权令牌（`TB_AGENT_TOKEN` / `TB_HUMAN_TOKEN` 等）只从环境变量读取。
- `ops/systemd/tradingboard-server.service.tmpl` 与 CI 统一注入 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`，保障 BLAS 归约确定性与内存边界。

## 算法版本

所有可能调整参数的算法与验证协议（风险阈值、RRG、规则信号、动量/选股、事件协议 `v2.1`、策略协议 `strategy-proto-v1.0`～`v1.3`）在模块内声明版本号与默认参数；改动即升级版本号并同步更新标准答案与哈希连续性回归测试。
