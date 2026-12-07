# tradingboard PRD（v2.7）

## 定位

**100% 开源纯净、独立可用的美股多空研究看板 + 确定性市场事实、内部广度、期权 IV、动量扫描、无状态估值研究与专业量化事件回测引擎**（打开浏览器或运行只读 `tb` CLI 即可独立使用，不依赖任何外部私有工作区）。

**核心边界原则：代码管事实与确定性验证，LLM 管研究与判断；开源纯引擎、单一自托管运行库与外部私有研究闭环彻底物理分离。**
- **本开源仓库（公仓纯软件引擎）**：负责零付费 FMP 公开行情/宏观/期权 IV/广度/财报数据管道、**7 页研究看板**、带 `schema_version` / `stability` 分级与 `{code, label}` 机器枚举的只读 `tb` CLI（含离线 `tb schema <cmd>`）与 HTTP API、无状态情景计算器、研究档案与事件验证引擎；**仓库内永不存放个人持仓、券商/IBKR 凭据、真实个股档案种子或私有挖掘事件**（未来仅可提供纯教学样例文件 `examples/`，默认不自动入库），**后端永不无人值守调用 LLM，永远不自动下单**。
- **单一自托管运行库（gitignored `data/tradingboard.sqlite`，默认仅本机回环监听）**：承载公开行情/宏观/财报增量快照，以及用户经内网 HTTP API 写入的私有已晋级事件、不可篡改 `event_trials` 试验账本与已发布估值研究档案（`dossier/1`）。
- **三条物理与权限隔离的自动化闭环边界**（禁止混用凭据与宿主机）：
  1. **Loop (a) 公仓软件工程 PR 工厂（模式 B）**：运行于独立隔离远程开发节点，仅持专用非 Owner GitHub App（关闭 `workflows`/`administration`），仅推 `agent/*` 分支与开 Draft PR，严禁触碰 `domain/**` / `gate_infra` / `T1` / `docs/PRD.md`；UI 大瘦身阶段暂停触碰核心页面热点文件。
  2. **Loop (b) 外部量化事件挖掘（RD-Agent 范式）**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），按人工研究方向生成声明式 `EventSpec` JSON，强制经由只增不改试验账本 `POST /api/events/trials` 接受专业量化回测协议 v2 验证，**仅人工审阅晋级后**才写入运行库并由私有工作区归档源码真源。
  3. **Loop (c) 外部估值研究档案 Worker**：运行于外部私有研究工作区（**零公仓 GitHub 写权限**），**事件驱动**（新指定标的 / 触发器命中 / 7 日内财报 / 价格穿越场景目标 / 超期复核，绝非每日全量重写），经 `tb valuation dossier validate` 校验后经内网 `PUT /api/valuation/dossiers/{sym}` 写入运行库。
- 观察池标的仅通过 CLI 参数、运行库或 `.gitignore` 隔离的 `.local/` 读取，严禁硬编码个人持仓进仓库。

## 核心原则

1. **纯事实输出，零操作指令。** 任何价格、广度、IV 分位、相对强弱、估值事实与回测统计均由本仓确定性计算并附 `as_of`，缺失即缺失（不补零、不沿用前值）；看板不输出指令型操作文案（如总览移除「保持保守」，改为客观状态），所有历史统计必须标明**独立轮次**与**相对无条件基准的超额**（严禁用重叠交易日制造虚假样本量）。
2. **先立量化硬门禁，再开自动挖掘。** `domain/` 纯函数零 I/O、零未来函数（必带点时截断测试）；自动事件挖掘必须经过不可绕过的预注册试验账本、独立轮次推断、安慰剂置换检验（≥5,000 次）、Purge/Embargo Walk-Forward + 封存最终 OOS、全局 BH-FDR（`q ≤ 0.10`）多重检验校正、单危机剔除与参数平台稳定性检验。
3. **数据诚实与质量门禁。** SP500 内部广度强制 **≥95% 成分覆盖率门禁**并显式标注静态成分列表幸存者偏差；无可靠免费源的指标（如 SPX GEX）仅预留扩展槽绝不硬凑；长桥指数 ETF 资金流强制标注为**盘中大单/主动流向代理**，严禁冒充一级市场官方申赎净流入。
4. **整体 UI 减法与信息层级纪律。** 每页只回答 1 个核心问题、首屏 3 行内给结论、单表 ≤7 列、单页 ≤1 个主切换开关，专家参数下沉 `tb` CLI；每次页面重构 PR 必须净减少代码与屏幕噪音，并由 `verify-tradingboard` 核验。
5. **契约稳定分级与开源纯净。** `tb` CLI 按 `stable` / `experimental` 分级锁契约（仅对不再大改的事实接口锁 golden fixture，重构中模块先标 `experimental`，增字段不升 major，删改升 major 并保留旧字段至少一版）；`dossier/1` 在 schema 层（`extra="forbid"` + 仓位/交易指令词黑名单）硬拒绝任何个人持仓、股数、成本、仓位比例或买卖指令，`tb` CLI 保持严格只读。
6. **零 Bypass Ruleset 与异构盲审。** 公仓 `main` 启用严格零 Bypass GitHub Branch Ruleset（禁止直推/强推/删分支，强制 PR + 4 项 CI 全绿 + `--no-ff` 合入），叠加 `make check`、`verify-tradingboard` 与异构非 Claude Gemini 独立盲审（详见 [GOVERNANCE.md](GOVERNANCE.md)）。

## v2.7 7 页研究体系与底层引擎全景

| 模块 / 页面 | 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- |
| **页 1：总览（Regime 驾驶舱）** | 30 秒看清客观多空环境：3 行纯事实抬头（客观状态 + 独立轮次与基准超额 + 四维通道解释，无操作指令）+ 仅展示人工晋级且过硬门槛的宏观事件提示 | `GET /api/screens/market`、`tb snapshot market`（`tb.market/1`） |
| **页 2：市场广度与结构** | 大小盘与等权背离（`SPY/QQQ/IWM`、`RSP ÷ SPY`、`QQQ ÷ SPY`、`RUT ÷ NDX`）+ SP500 内部广度（`20EMA / 50MA / 200MA` 占比、52 周净新高、进攻/防守比）；**≥95% 覆盖门禁** + 幸存者偏差标注 | `GET /api/screens/breadth`、`tb snapshot breadth`（`tb.breadth/1`） |
| **页 3：波动、信用与期权 IV 曲线** | CBOE 官方免费 CSV（`VIX9D/VIX/VIX3M/VIX6M/VXN/SKEW` 倒挂判定与 1Y/5Y 分位；GEX 诚实缺省槽）+ 信用/流动性/资金管道纯描述面板 | `GET /api/screens/volatility`、`tb snapshot volatility`（`tb.volatility/1`） |
| **页 4：聪明钱与板块轮动** | CFTC COT 机构持仓分位（纯描述）+ 长桥核心指数 ETF 大单代理 + 11 SPDR & 13 科技/AI 细分 RRG 轮动与伸展分位 | `GET /api/screens/sectors`、`tb snapshot sectors`（`tb.sectors/1`） |
| **页 5：动量候选发现器（冻结瘦身）** | **本阶段冻结特征扩张**：瘦身为 ≤6 列极简周度候选发现器（发现新进/回调标的，一键送入观察池/估值研究），专家参数全部下沉 CLI | `GET /api/screens/momentum`、`tb momentum scan`（`experimental`） |
| **页 6：估值研究台（研究收件箱）** | 默认按「需关注优先级」排序（触发器命中 / 7 日财报 / 破目标价 / 超期复核）；单票聚焦 3 条核心论点 + Bear/Base/Bull 现价轨道 + 触发器 + 版本差异，原始财务与无状态情景计算收进抽屉 | `tb valuation facts`、`tb valuation calc`、`tb valuation dossier {list\|get\|history\|validate}`、`/api/valuation/dossiers/*` |
| **页 7：事件实验室（专业量化验证）** | 声明式事件规则、不可篡改 `event_trials` 试验账本与专业量化回测协议 v2（独立轮次、安慰剂置换、封存 OOS、BH-FDR、危机剔除），仅人工晋级后挂出总览 | `/api/events`、`POST /api/events/trials`、`tb event-backtest --spec`（`experimental`） |
| **底层：数据管道与标准 CLI 契约** | [数据与更新](modules/data.md)（零付费 FMP：Massive/Yahoo/FRED/CBOE/CFTC/EDGAR/长桥 + 历史只读 `mode=ro`）；[标准 CLI](modules/cli.md) 与 [CONTRACT_CHANGELOG.md](../CONTRACT_CHANGELOG.md) | `make refresh`、`tb schema {list\|<cmd>}`、`tb legacy check`、`tb warm` |

## v2.7+ 分阶段路线（与 [GOVERNANCE.md](GOVERNANCE.md) 注册表对齐）

- **已完成基线（`v2.7.0` 公仓根基线）**：完成零 FMP 7 页底座、动量 v4/v5、估值档案 `dossier/1`、事件引擎 v1.1、PR 工厂三道防线与任务 B `tb` CLI 稳定契约，归档历史私仓至 `tradingboard-archive` 并发布干净公仓 `v2.7.0` + 零 Bypass `main` Ruleset。
- **Phase 0 收尾（当前）**：对齐本 PRD 至 v2.7 与 [GOVERNANCE.md](GOVERNANCE.md) 公仓归档及零 Bypass PR 合入流。
- **Phase 1（整体 UI 大瘦身，暂不放 PR 机器人碰核心页面）**：
  1. **`v2.7-p1a` 总览 3 行纯事实抬头**：`domain/risk` 升级独立轮次 + 相对无条件基准超额（T1），前端移除指令型 `保持保守` 与冗余混色标签（T2）；
  2. **`v2.7-p1b` 动量榜瘦身（T2）**：瘦身为 ≤6 列周度新进/回调候选发现器，v5 专家参数下沉 CLI，冻结动量新特性；
  3. **`v2.7-p1c` 估值研究台瘦身（T2）**：重构为按需关注排序的「研究收件箱」，财务与情景计算收进抽屉。
- **Phase 2（专业量化事件回测底座，T1 人工主导）**：升级 `domain/events.py` 协议 v2（独立轮次 + 安慰剂置换 + Purge/Embargo OOS + 不可篡改 `event_trials` 账本 + BH-FDR + 稳健性/增量检验）与 `POST /api/events/trials`，并重验现有事件。
- **Phase 3（外部私有研究闭环 + 公仓 PR 工厂）**：私有侧先接 **Loop (c) 事件驱动估值研究 Worker**，再接 **Loop (b) RD-Agent 事件挖掘 Worker**；Phase 1 完成后在隔离远程开发节点上线公仓 **Loop (a) 7×24 PR 工厂**（专用 GitHub App、影子模式，仅限非热点 T2/T3 测试/文档/小修）。

## 全局决定与明确不做

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 仅美股：股票、ETF、指数、期权隐含波动率指数，以及看板所需的期货、美债收益率与外汇 |
| 数据节奏与部署 | 开盘前基于上一完整交易日收盘数据运行；自托管单用户运行（Linux `systemd` / macOS `launchd`，仅回环监听 `127.0.0.1:4200`）；外部历史源一律只读（SQLite `mode=ro`） |
| 明确不做 | 个人持仓管理、IBKR/券商同步、个人仓位纪律/现金下限/双穿透风控、自动下单、高频行情、后台无人值守调用 LLM、自动晋级事件、每日全量重写估值档案、在公仓提交私有事件或个人观察池种子、动量 v6 特性扩张、新闻爬虫、手画线、多用户 SaaS |

## 代码与数据铁律

- 合并前门控：① 公仓 `main` 零 Bypass Ruleset + 4 项 CI 全绿（含 `bot-path-guard`）；② 本地 `make check` + `verify-tradingboard` 实测；③ 异构非 Claude Gemini 独立盲审与分层放行。
- 本地运行数据与私密文件（`data/`、`.local/`、`.env`、`private/`）由 `.gitignore` 与 CI 隐私卫生检查严格隔离，严禁提交到 Git。
