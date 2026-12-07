# tradingboard PRD（v2.3）

## 定位

**100% 独立可用的个人美股多空研究看板 + 确定性市场事实、内部广度、期权 IV、动量扫描、无状态估值研究与事件回测引擎**（纯软件开源仓库，打开浏览器即可独立使用，不依赖任何外部消费工作区）。

**核心边界原则：代码管事实与计算，LLM 管研究与决策；公共引擎与私人策略彻底独立、物理分离、可插拔解耦。**
- 本仓库负责：行情/宏观/期权 IV/广度/大单代理数据管道、**研究看板页面**、只读标准 `tb` CLI（JSON / Markdown）与 HTTP API、参数化动量回调扫描、观察池估值研究台（客观事实 + 无状态情景计算器 + 仅存 gitignored 运行库的已发布研究档案 `dossier/1`）、公开 ETF 成分权重只读导出，以及事件流历史回测引擎。
- 外部私有消费工作区（可选将本仓库 `tb` CLI / HTTP API 作为 Tier 1 高质量上下文消费）负责：个人交易主线、主观买卖论点与私有计划、**个人持仓、券商/IBKR 同步、仓位比例/目标权重、现金下限及含个人资金的双穿透风控**。
- 外部舆情/内容系统负责：每日新闻收集、社交情绪雷达与内容发布。
- 观察池标的仅通过 CLI 参数或 `.gitignore` 隔离的 `.local/` 读取，严禁硬编码进仓库；系统**永远不自动下单**。

## 核心原则

1. **代码管事实，LLM 管判断。** 任何价格、广度、IV 分位、相对强弱、估值事实与回测统计均由本仓确定性计算并附时间戳（`as_of`），缺失即缺失，不补零、不沿用前值。
2. **先定契约与基准测试，再写计算逻辑。** `domain/` 纯函数零 I/O，关键算法必须带标准答案与点时截断防未来函数单测。
3. **数据诚实与质量门禁。** SP500 内部广度强制 **≥95% 成分覆盖率门禁**（不足则阻断出数或标不可用）并显式标注静态成分列表幸存者偏差；无可靠免费源的指标（如 SPX GEX）仅预留扩展槽绝不硬凑；长桥指数 ETF 资金流强制标注为**盘中大单/主动流向代理**，严禁冒充一级市场官方申赎净流入。
4. **规则先回测、防过拟合，后上看板。** 事件流回测必须完整输出样本量、区间、分周期收益、胜率、最大回撤、对照与失效条件；总览页宏观事件提示与回测引擎共享同一判定函数，仅展示通过硬门槛的触发信号。
5. **开源纯净、事实/研究与个人仓位解耦。** 情景计算器（`POST /api/valuation/calc` / `tb valuation calc`）保持 100% 无状态；已发布估值研究档案（`dossier/1`）仅在 gitignored 运行库中按版本只增不改存储基本面研究结论，明确区分 **「估值研究目标价」≠「个人挂单价格梯」**，并在 schema 层（`extra="forbid"` + 仓位/交易指令词黑名单）硬拒绝任何个人持仓、股数、成本、仓位比例或买卖指令；`tb` CLI 保持严格只读，写入仅走 HTTP；新增代码与文档零个人持仓、零券商凭据、零本地绝对路径。
6. **风险分层门控与异构盲审。** 合并 `main` 遵循 `make check` + `verify-tradingboard`（`TB-P0b` 安装）+ 异构非 Claude Gemini 独立盲审与 `make land` 保险丝（详见 [GOVERNANCE.md](GOVERNANCE.md)）。

## v2.3 6 页研究体系与底层引擎全景

| 模块 / 页面 | 定位与核心能力 | 关键接口 / CLI |
| --- | --- | --- |
| **页 1：总览（Regime 驾驶舱）** | 30 秒定多空环境：趋势 / 广度 / 波动 / 信用四维客观灯号（日切变化 + `as_of`）+ 过硬门槛宏观事件流提示 | `GET /api/screens/market`、`tb snapshot market` |
| **页 2：市场广度与结构** | 大小盘与等权背离（`SPY/QQQ/IWM`、`RSP ÷ SPY`、`QQQ ÷ SPY`、`RUT ÷ NDX`）+ SP500 内部广度（`20EMA / 50MA / 200MA` 占比、52 周新高-新低、进攻/防守比）；**≥95% 覆盖率门禁** + 幸存者偏差标注 | `TB-P1`/`TB-P2` 拆分落地，对应只读 API 与 `tb` CLI |
| **页 3：波动、信用与期权 IV 曲线** | CBOE 官方免费 CSV（`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW` 期限结构倒挂与 1Y/5Y 分位；GEX 诚实暂不强做、仅预留扩展槽）+ 信用与跨资产流动性（`MOVE`、`HY_OAS`、`HYG ÷ IEF`、`NFCI`、`SOFR`、`DXY`、`USDJPY`、美债曲线、铜金比、原油、黄金） | `TB-P1`/`TB-P2` 拆分落地，对应只读 API 与 `tb` CLI |
| **页 4：聪明钱与板块轮动** | CFTC COT 机构持仓分位独立面板（`ES / NQ / 黄金 / 美债 / 美元`）+ 长桥核心指数 ETF 大单资金分布（`SPY/QQQ/IWM/RSP/HYG/TLT`，诚实标注 `ETF Block/Active Flow Proxy`）+ 11 SPDR & 13 科技/AI 细分 RRG 轮动 | `GET /api/screens/sectors`、`tb snapshot sectors` |
| **页 5：动量与扫描（Screener）** | 基于 SP500 + 自建科技篮子的参数化「强趋势 + 回调到位 + 流动性/财报窗口过滤」扫描 | `GET /api/screens/momentum`、`tb momentum scan` |
| **页 6：观察池估值研究台** | 提供观察池横向对比（含 EPS 一致预期修正、财报倒计时与已发布研究档案目标价空间）+ 分商业模式单票事实与无状态情景计算 + 已发布基本面研究档案（`dossier/1`，每日按实时现价确定性重算目标价空间、重定价/失效触发器与复核新鲜度，绝不接收个人仓位/挂单字段） | `tb valuation facts`、`tb valuation calc --spec`、`tb valuation dossier {list\|get\|history\|validate}`、`/api/valuation/dossiers/*`、公开 ETF 成分权重只读导出 CLI |
| **底层：数据管道与事件流回测** | [数据与更新](modules/data.md)（FMP + 长桥 `global` 回退与熔断 + FRED + CBOE + 历史源只读 `mode=ro`）；事件流回测与点时防前瞻引擎；[标准 CLI](modules/cli.md) | `make refresh` / `make refresh-spx`、`tb legacy check`、`tb event-backtest --spec` |

## 版本路线（与 [GOVERNANCE.md](GOVERNANCE.md) PR 注册表对齐）

- **已完成基线（1.0 + v2.0 `V2-00a`～`V2-03h`）**：市场与板块底座、FMP+长桥回退、本机路径清理、`tb` 标准 CLI（市场/板块快照）、SPMO v3 动量扫描与 510 标的 GICS 11 行业映射。
- **v2.3 分阶段序列**（严格切片、逐 PR 盲审与门控并入 `main`）：
  1. **前置对齐**：同步 `PRD.md`、`GOVERNANCE.md`、`architecture-v2-roadmap.md`、`conventions.md` 与 PR 模板至 v2.3。
  2. **`TB-P0`（Slice A 收口 + 机械门控底座，T1）**：`TB-P0a` 收口日刷瘦身、`LONGBRIDGE_REGION=global`、空日线回退、8% 尺度保护与 402/429 降级并连续实测通过；`TB-P0b` 按 `pstack-antigravity` 生成 `verify-tradingboard` 并安装 `tier-map.yaml`、`make verify-smoke` 与 `make land`。
  3. **`TB-P0.5`（500 股日刷 429 雪崩根治，T1）**：核实 FMP EOD Bulk 能力，落盘全局令牌桶限速、增量拉取、分批回补与长桥单 worker 串行熔断。
  4. **`TB-P1`（核心数据与无状态 CLI 底座，T1/T2）**：CBOE IV 曲线与分位 + 长桥 ETF 大单代理 + SP500 内部广度（≥95% 门禁）+ 公开 ETF 权重只读导出 CLI。
  5. **`TB-P2`（前端页面 1–5 精细拆分，T2）**：拆细 `MarketPage` 为页面 1–5（解耦旧 `cash_floor`），`verify-tradingboard` 真机浏览器零报错 + 截图验收。
  6. **`TB-P3`（无状态观察池估值研究台，T1/T2）**：剥离 `valuation.py` 个人字段，交付页面 6 与 `tb valuation facts` / `tb valuation calc` CLI。
  7. **`TB-P4`（事件流回测引擎，T1/T2）**：声明式 `tb event-backtest --spec`（含只读历史索引支持与防前瞻测试），并与总览页共用过门槛判定函数。
  8. **`V2-99`（收尾退役，T2）**：清理剩余未路由 1.0 冻结后端模块与旧路由。

## 全局决定与明确不做

| 事项 | 决定 |
| --- | --- |
| 标的与范围 | 仅美股：股票、ETF、指数、期权隐含波动率指数，以及看板所需的期货、美债收益率与外汇 |
| 数据节奏 | 开盘前基于上一完整交易日收盘数据运行；不做盘中高频/分钟级行情；外部历史源一律只读（SQLite `mode=ro`） |
| 运行与 CI | 本机单用户运行（launchd 定时更新与常驻托管）；GitHub Actions 与本地执行 `make check` |
| 明确不做 | 个人持仓管理、IBKR/券商同步、个人仓位纪律/现金下限/双穿透风控、个人估值策略（`play/ladder/decision`）、自动下单、高频行情、通用拖拽回测/黑盒机器学习、新闻与舆情爬虫、手画线（TradingView）、多用户 SaaS、后台无人值守调用 LLM |

## 代码与数据铁律

- 合并前门控：① `make check` 全绿（`ruff`、`pytest` 含零裸 `if`、OpenAPI 契约与前端类型/测试/构建）；② `verify-tradingboard`（`TB-P0b` 后启用）；③ 异构非 Claude Gemini 独立盲审与分层 `make land` 保险丝。
- 本地数据与私密文件（`data/`、`.local/`、`.env`、`private/`）由 `.gitignore` 严格隔离，严禁提交到 Git。
