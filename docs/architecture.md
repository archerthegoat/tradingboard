# 架构

跨模块的技术约定。各模块自己的接口、表和计算规则写在 `docs/modules/` 对应文档里。参考依据见 [设计参考](design-references.md)。

## 技术栈

| 层 | 选择 |
| --- | --- |
| 后端 | Python 3.12（uv 管理）、FastAPI、Pydantic v2、标准库 `sqlite3`、httpx、PyPI `numpy>=2.2` + `scipy>=1.15`（v4 数值量化、协方差/PCA、因果 GARCH 与蒙特卡洛引擎；后续有充分依据的表格/横截面/研究模块允许引入 `pandas` 或可选研究框架如 `qlib`；既有 v3.3 账本耦合纯 Python 模块冻结保哈希连续；systemd 与 CI 固定单线程 BLAS 保障确定性与内存边界） |
| AI / Agent 分层 | 后端永不无人值守调用 LLM（1.0 DeepSeek 模块已退役）；所有研究与判断由外部独立 Agent 工作区经由 AI-Native `tb` CLI / HTTP JSON API 控制面驱动 |
| 外部数据 | 零付费 FMP 公开管道：Massive、Yahoo v8（含 `events=div,split` 分红事实）、FRED、CBOE、CFTC、SEC EDGAR、长桥命令行 `longbridge`（OAuth 登录由其本机保存），详见 [data](modules/data.md) |
| 定时任务 | 生产为 Linux `systemd` 定时器（`2 vCPU / 8 GB RAM` 轻量云主机），本机兼容 macOS `launchd` |
| 前端 | Vite、React 19、TypeScript 5.9（openapi-typescript 依赖 TypeScript 5 的编译器 API，暂不升级到 7）、TanStack Query、React Router、Tailwind CSS、shadcn/ui |
| 图表 | lightweight-charts v5（K 线、比值图、截图）；RRG 用自写 SVG 组件 |
| 契约 | FastAPI 导出 `openapi.json` → `openapi-typescript` 生成前端类型 → `openapi-fetch` 调用 |
| 存储 | 单个 SQLite 文件 `data/tradingboard.sqlite`（不入库） |
| 密钥 | `.env`：`FMP_API_KEY`、`DEEPSEEK_API_KEY`（不入库）；长桥登录由 `longbridge auth login` 保存在本机 |

## 目录

```
backend/
  app/
    domain/      纯计算，严格零 I/O、零 adjclose、零全局 RNG、BARE_IF_LIMIT=0：v3.3 冻结纯 stdlib 账本模块 + v4 numpy/scipy 数值量化（quant_math）、波动周期稳定性（regime_stability）与蒙特卡洛（monte_carlo）模块
    data/        外部公开数据源适配器与全部 SQL（store.py）
    screens/     读视图与事件/策略/档案/模拟接口，返回模型与路由同文件维护
    actions/     受控写操作（观察池、数据刷新等，开启 TB_WRITE_TOKEN 时统一鉴权）
    cli/         AI-Native 控制面 CLI `tb`（亦可 `python -m app.cli`）：支持 `--db`/`--api` 双通道、结构化 JSON/错误信封与语义退出码，见 modules/cli.md
    db.py        连接、schema.sql、迁移
    deps.py      请求依赖：数据库连接、FMP 客户端、当前时间（测试中替换）
    universe.py  代码中固定的名单分区
    main.py      应用组装；有前端构建产物时一并托管
  scripts/       命令行入口：导出契约、导入、更新、写入名单
  tests/
    fixtures/    K 线样本、算法标准答案
frontend/
  src/
    api/         schema.d.ts（生成）、client.ts、queries.ts（纯只读查询，v4 强制 0 useMutation）
    pages/       4 大纯只读核心工作台（市场 / 估值事实 / 实战雷达 / 量化验证）
    components/  图表等可复用纯只读组件
ops/systemd/     Linux 生产 systemd 服务与定时器模板（含单线程 BLAS 环境变量）
ops/launchd/     macOS 本地定时任务配置
openapi.json     由后端导出，提交入库，用于漂移检查
```

依赖方向：`cli/screens/actions → data → domain`（`domain` 严格零 I/O 且不依赖任何其他层；v3.3 账本耦合模块保持纯 stdlib，v4 数值模块授权依赖 `numpy` / `scipy` 及获批研究库并禁止全局 RNG）。

## 运行方式

| 命令 | 用途 |
| --- | --- |
| `make dev` | 开发：后端 8000 端口（自动重载），Vite 5173 端口，`/api` 代理到后端 |
| `make start` | 日常使用：构建前端，由 FastAPI 在 `127.0.0.1:4200` 一并托管页面和接口；页面路由回退到 `index.html`，未知的 `/api/...` 仍返回 404 |
| `make serve-install` | 同 `make start`，但交给 launchd 常驻：登录后自动启动，进程退出后 10 秒内重启，日志在 `data/logs/server.log`。运行的是当前检出的代码，切换分支或拉取后执行 `make serve-restart`。常驻期间不要再运行 `make start`，两者都占用 4200 端口 |

两种方式都从仓库根目录的 `.env` 读取密钥。

## 前后端契约

1. 后端每个路由声明 Pydantic 返回模型和 `operation_id`。
2. `make api`：导出 `openapi.json`，再用 openapi-typescript 生成 `frontend/src/api/schema.d.ts`。
3. 前端为 100% 纯只读可视化驾驶舱（`0 useMutation`），只通过 `api/queries.ts` 读取接口，类型全部来自生成文件；所有写操作统一由外部 Agent 或终端经 `tb` CLI / HTTP API 执行。
4. `make check` 重新生成一份契约，与工作区中的文件比对，不一致即失败。

## 接口约定

- **读取**：一个页面一个接口，路径为 `GET /api/screens/<页面>`，返回该页面渲染的全部内容。两个页面共用的逻辑放在后端函数里共享，不做通用查询接口。
- **写入**：放在资源接口上，例如 `POST /api/watchlist`。
- 每个路由都声明 Pydantic 返回模型；前端需要分支处理的枚举用 `Literal`。
- 返回内容只含页面需要的业务字段：名称、数值、日期、来源、限制；不返回路径、堆栈等系统细节。

## 共享数据

行情与序列表（`instruments`、`daily_bars`、`series_points`、`etf_holdings`、`flow_snapshots`）归 [data](modules/data.md) 模块所有，其他模块只读。周线、均线和各类指标都从这些表现算，不另存副本。估值区间是季度快照，存在 `valuation_snapshots`，不随每日收盘重算，见 [估值](modules/valuation.md)。计划与持仓在本机 `data/plan/`，不入库，见 [计划与持仓](modules/plan.md)。

表结构变更写成 `db.py` 中 `MIGRATIONS` 的新一条，按 `PRAGMA user_version` 依次执行。每个请求使用独立连接；由于 FastAPI 会在不同线程上创建和使用它，连接以 `check_same_thread=False` 打开。

## 运行与可迁移性

现行生产方案为常开轻量 Linux 云主机（Ubuntu 24.04 LTS、`2 vCPU / 8 GB RAM`，详见 [部署](deployment.md)），仅监听回环 `127.0.0.1:4200`；早期 Cloudflare Python Workers 调研所遗留的“零 `numpy`/`pandas`”约束已在 v4.0 正式退役，以下良好工程隔离约束继续保留：

- 数据库访问集中在 `data/store.py`，保持单文件 SQLite 简洁可迁移。
- 定时任务写成普通函数，由命令、Linux `systemd` 或 macOS `launchd` 调用。
- 处理 HTTP 请求时不读写额外本机文件（SQLite 数据库除外）；密钥与 `TB_WRITE_TOKEN` 只从环境变量读取。
- `ops/systemd/tradingboard-server.service.tmpl` 与 CI 统一注入 `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`，保障 BLAS 归约确定性与低内存占用。

## 算法版本

所有可能调整参数的算法（风险阈值、RRG、规则信号、分析核对）在模块内声明版本号和参数；改动即升级版本号，并同步更新标准答案测试。
