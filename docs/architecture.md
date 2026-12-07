# 架构

跨模块的技术约定。各模块自己的接口、表和计算规则写在 `docs/modules/` 对应文档里。参考依据见 [设计参考](design-references.md)。

## 技术栈

| 层 | 选择 |
| --- | --- |
| 后端 | Python 3.12（uv 管理）、FastAPI、Pydantic v2、标准库 `sqlite3`、httpx；计算用纯 Python，不用 pandas、numpy |
| LLM | DeepSeek API（OpenAI 兼容），`openai` SDK；默认 `deepseek-flash`，详见 [analysis](modules/analysis.md) |
| 外部数据 | FMP（日线、ETF 持仓）、FRED 公开 CSV、长桥命令行 `longbridge`（OAuth 登录由它自己保存），详见 [data](modules/data.md) |
| 定时任务 | macOS launchd：每日数据更新（含 ETF 持仓与长桥资金分布） |
| 前端 | Vite、React 19、TypeScript 5.9（openapi-typescript 依赖 TypeScript 5 的编译器 API，暂不升级到 7）、TanStack Query、React Router、Tailwind CSS、shadcn/ui |
| 图表 | lightweight-charts v5（K 线、比值图、截图）；RRG 用自写 SVG 组件 |
| 契约 | FastAPI 导出 `openapi.json` → `openapi-typescript` 生成前端类型 → `openapi-fetch` 调用 |
| 存储 | 单个 SQLite 文件 `data/tradingboard.sqlite`（不入库） |
| 密钥 | `.env`：`FMP_API_KEY`、`DEEPSEEK_API_KEY`（不入库）；长桥登录由 `longbridge auth login` 保存在本机 |

## 目录

```
backend/
  app/
    domain/      纯计算，不做 I/O：周线聚合、均线、转折点、风险状态、板块指标、RRG、分析核对与状态跟踪、规则与回测
    data/        外部来源（fmp.py 等）与全部 SQL（store.py）
    analysis/    组装 LLM 输入、提示词、调用与解析
    screens/     每个页面一个读接口，返回模型与路由写在同一个文件里
    actions/     写操作：名单、更新数据、生成与保存分析、对冲规则
    cli/         标准只读 CLI `tb`（亦可 `python -m app.cli`）：复用 screens 读逻辑，输出 JSON / Markdown 标准信封，见 modules/cli.md
    db.py        连接、schema.sql、迁移
    deps.py      请求依赖：数据库连接、FMP 客户端、当前时间（测试中替换）
    universe.py  代码中固定的名单分区
    main.py      应用组装；有前端构建产物时一并托管
  scripts/       命令行入口：导出契约、导入、更新、写入名单
  tests/
    fixtures/    K 线样本、算法标准答案
frontend/
  src/
    api/         schema.d.ts（生成）、client.ts、queries.ts（全部查询与写操作）
    pages/       每个页面一个目录，对应一个 screens 接口
    components/  图表等可复用组件；ui/ 为 shadcn 组件
ops/launchd/     定时任务配置
openapi.json     由后端导出，提交入库，用于漂移检查
```

依赖方向：`cli/screens/actions → analysis → data → domain`（`cli` 只调用 `screens` 的读函数）。`domain` 不依赖任何其他层。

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
3. 前端只通过 `api/queries.ts` 调用接口，类型全部来自生成文件。写操作成功后统一让名单和图表查询失效，由 TanStack Query 重新读取，前端不手动修改缓存。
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

v0.1 在本机运行。云端部署暂时搁置，调研和方案见 [部署](deployment.md)。为了以后能迁移，现在就遵守：

- 数据库访问只在 `data/store.py` 里，SQL 只用 D1 也支持的 SQLite 写法。
- 定时任务写成普通函数，由命令或 launchd 调用。
- 处理请求时不读写本机文件，数据库除外；密钥只从环境变量读取。

## 算法版本

所有可能调整参数的算法（风险阈值、RRG、规则信号、分析核对）在模块内声明版本号和参数；改动即升级版本号，并同步更新标准答案测试。
