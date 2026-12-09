# 数据与更新

## 用户结果

页面打开就有数据可看，不联网。数据每个交易日收盘后自动更新，不用记着去点；需要时也可以点"更新数据"手动补齐。某个来源失败时，旧数据照常可读，并说明哪里失败。

## 数据来源

所有日线统一为**拆股调整、不含现金分红调整**的价格（Yahoo v8 `indicators.quote[0].close` 或 Massive `adjusted=true`），与 4192 和历史面板一致。自 **v2.4.2a** 起，默认刷新链路与 `POST /api/data/refresh` 实现**零付费 FMP 依赖**（即便 `.env` 留有 `FMP_API_KEY` 也不会触发任何 FMP 请求）。当 `.env` 配置了免费 **Massive（原 Polygon.io）** Key（`MASSIVE_API_KEY`，\$0/月 Stocks + Currencies Basic）时，默认自动切换至 `--source massive`（云端优先、规避机房 IP 被 Yahoo 429 限流）；未配置时保持 `--source yahoo`；长桥降级为受 30 日去重 120 标的预算台账（`longbridge_symbol_budget`）约束、服务四大美股现金指数与核心 ETF/观察池/自建篮子且强制 `--adjust none` 不复权的日线源。

| 数据 | 来源 | 范围 | 更新 |
| --- | --- | --- | --- |
| 个股、ETF、指数日线（含 `SPX/NDX/DJI/RUT/VIX`） | **云端免费官方源（`MASSIVE_API_KEY` 已配时自动启用）**：美股/ETF/美股 ADR（含 `SKHY`）走 Massive Stocks Basic `grouped/stocks`（`adjusted=true`，仅拆股不调分红，1 次请求覆盖全美 ~12,000 标的，5 req/min，美东午夜 00:00 解锁 EOD；`BRK-B`→`BRK.B` 自动映射，批量增量按每只 `d >= stored_max` 切片防历史跨源误隔离，拆股自愈保留 2 年前历史）+ 四大美股现金指数（`SPX/NDX/DJI/VIX`）走长桥 `--adjust none` + `RUT` 走 CBOE 官方免费 `RUT_History.csv`（含 7 天接缝容差校验，失败回退 Yahoo）；未配 `MASSIVE_API_KEY` 时走原生 `httpx` Yahoo v8 Chart API（单 worker 1.5 req/s ±30% 抖动 + 429/999 退避与连续 5 次熔断）+ 预算制长桥不复权备用 | 2010 年或上市日至今（Massive 免费回补窗口 720 天）；`BRK.B`→`BRK-B`、`BF.B`→`BF-B` | 每日 07:00 定时、08:15 & 13:15 补拉、按钮、`make refresh` / `make refresh-spx` |
| 看板宏观日线（`MOVE/DXY/US3M/US10Y/US30Y`、商品 `GOLD/SILVER/COPPER/WTI`、外汇 `USDJPY/USDTWD`） | **`--source massive` 下**：`MOVE`（`.MOVE`）、`COPPER`（`@HG.1`）、`WTI`（`@CL.1` 主力期货）与美债收益率（`US3M/US2Y/US10Y/US30Y`）优先走 CNBC Harmony 公开 T+0 日线（首次从 FRED 切换经重叠一致性校验后仅原子替换近 2 年窗口，保留 2010 年起长期历史；稳态执行 7 日接缝校验，利率 ≤2bp、价格 ≤0.3%，异常闭环隔离）；`WTI/US3M/US2Y/US10Y/US30Y` 未切源前若 CNBC 异常自动回退 FRED 官方免费 CSV（`DGS3MO/DGS2/DGS10/DGS30/DCOILWTICO`）；`USDJPY/USDTWD`（及若返回的 `XAUUSD/XAGUSD`）走 Massive Currencies Basic `grouped/fx`，并按 ICE 官方 6 货币加权公式纯域合成 `DXY`；其余专有/非美标的（`YCA.L` 及异常回退的 `RUT/MOVE/COPPER/GOLD/SILVER`）保留 Yahoo 尽力尝试（429 诚实展示滞后但不阻断云端 SLA）。**`--source yahoo` 下**沿用 Yahoo v8 固定代码映射 | 2010 年至今 | 同上 |
| ETF 前 15 大持仓 | **发行方免费直源（v2.4.2b）**：SSGA 每日 `.xlsx`（纯标准库 `zipfile`+`xml`，覆盖 11 个 `XL*` + `XBI` + `KRE` + `SPY` 共 14 只）；无免密公开直连文件的发行方（BlackRock iShares `SOXX/IGV/ITA/IWM/MTUM/USMV/HYG/IEF/TLT`、VanEck `SMH`、First Trust `SKYY/CIBR/GRID`、Global X `DTCR`、Invesco `QQQ/RSP`）诚实标注 `暂无免费持仓源`，**零 FMP 回退、零反爬绕过** | 每个受支持 ETF 一份前 15 大快照，记录 `as_of` | 每周六 10:00（`--weekly`）；受支持持仓 SLA 10 交易日 |
| FRED 宏观信用、利率与资金管道序列（17 条官方零 Key CSV） | FRED 公开 CSV（`fredgraph.csv?id=<ID>`），严格遵守 `upsert_series` **只增不删不变量**（绝不删除已有超 3 年的 `HY_OAS` 历史行）：<br>• 既有 6 条：`VIX3M`（`VXVCLS`）、`HY_OAS`（`BAMLH0A0HYM2`，ICE BofA 自 2026-04 起在 FRED 全站限制为近 3 年滚动窗口）、`US2Y`（`DGS2`，`history_start="1986-01-01"`）、`REAL10Y`（`DFII10`，`history_start="2003-01-02"`）、`NFCI`（周度全历史重估）、`SOFR`（`%`，2018-04-03+，T+1）<br>• Wave 2C-1 & v3.0 新增 11 条：`IORB`（`%`，2021-07-29+，T+0）、`IOER`（`%`，2008-10-09..2021-07-28 停更，T+0，入库补齐后永不再请求，与 `IORB` 零缺口拼接）、`RPONTSYD`（Billions USD，2000+，T+1，SRF 动用）、`RRPONTSYD`（Billions USD，2003+，T+1，ON RRP 缓冲）、`WRESBAL`（Millions USD，2002+，H.4.1 周均至周三→周四 16:30 ET 发布→周五 `+2d` 可用）、`WALCL`（Millions USD，2002+，H.4.1 周三水平→周五 `+2d`，仅分项拆解）、`WDTGAL`（Millions USD，2002+，H.4.1 周三水平→周五 `+2d`，严禁用 `WTREGEN`）、`BAA10Y`（`%`，1986+ 无截断，T+1，`events_eligible=True`）、`AAA10Y`（`%`，1986+ 无截断，T+1，`events_eligible=True`，与 `BAA10Y` 纯域衍生 `BAA_AAA` 信用质量利差）、`ANFCI` 与 `NFCILEVERAGE`（Z 分数，1971+，周五截止→次周三 `+5d` 发布，每周全历史重估 upsert，`events_eligible=False`）<br>• `--source massive` 下 `US2Y` 优先走 CNBC T+0 覆盖近 2 年窗口；`VIX ÷ VIX3M` 优先消费 `CBOE_VIX3M` | 按各序列历史起点至今（1971/1986/2000/2002/2003/2008/2010/2018/2021）；停更 `IOER` 补齐后跳过 | 同上（市场看板、波动/信用管道面板与事件研究） |
| Shiller 标普500 长历史估值（`SPX_CAPE`） | DataHub 维护的 Robert Shiller Yale IE 公开 CSV 镜像（零 Key、纯标准库 CSV 解析），按只增不删写入 `series_points`（`SPX_CAPE`，`source='shiller'`）；因果可用规则为 `monthly_next_15th`（`YYYY-MM-01` 观测在次月 15 日及之后首个 NYSE 交易日才可用，杜绝月中均价与 CPI 前瞻），与 `REAL10Y`（T+1）纯域衍生 `SPX_ERP` | 1881 年至今月频 CAPE（`PE10`） | 每日/每周刷新自动检查，未滞后当月预期发布则 0 次外部请求；拉取失败 `non_blocking` 保留旧数据 |
| 期权隐含波动率期限曲线（`VIX9D / VIX / VIX3M / VIX6M / VXN / SKEW`） | CBOE 官方免费每日 CSV（`cdn.cboe.com` 自动跟随 `307` 重定向至 `cdn-api.cboe.com`，无需 API Key），写入 `series_points`（`CBOE_*`） | CBOE 官方公开全历史至最新收盘 | 每日定时、"更新数据"按钮、`make refresh` |
| SP500 内部市场广度与核心指数结构（`SOXX` 已纳入 `TRACKED`） | 基于 `daily_bars`（SP500 成分股 + `SPY/QQQ/IWM/RSP/RUT/NDX/XLY/XLP/XLK/XLU/SOXX`）计算；强制 ≥95% 成分覆盖率门禁，不足阻断内部广度出数并显式提示幸存者偏差；未指定 `?as_of=` 且最新 `SPY` 日成分覆盖不足（如美东午夜 Massive EOD 尚未释放的早间窗口）时，自动向前最多回溯 5 个交易日取最近达标日并诚实标明 `internal.as_of`（显式 `?as_of=` 仍严格阻断） | 近 63 个交易日轨迹 + 结构比值 | 只读屏幕 `/api/screens/breadth` 与 `tb snapshot breadth` |
| 观察池与周度全市场 GAAP 财报事实 + 可选非官方一致预期 | **SEC EDGAR 官方 JSON（v2.4.2b；v3.1 `TB-S2` 增补 `dei` 封面股本）**：`company_tickers.json`（兼容 `GOOG`/`GOOGL` 共享 CIK）+ `submissions` 新报表号门控 + `companyfacts` 归一化入库 `financial_facts`（须在 `.env` 配置 `SEC_USER_AGENT`，≤8 req/s 限速；同时解析 `dei:EntityCommonStockSharesOutstanding` 并在解析入库前按 `(end_date, accn)` 整桶丢弃多类股冲突值以防 SQLite 主键覆盖；`share_basis` 支持 25:1/30:1/40:1/50:1 经典拆股严 1% 容差回退，且 `daily_pit_mcap_series` 仅在封面股本 `end_date >= diluted_end` 时优先使用并按 `filed <= as_of` 严格隔离冲突状态、仅借全期 ASC 260 拆股系数对齐复权日线；IFRS 20-F 暂不纳入 `Capped-CW` 市值分母并诚实标注；存量 v3.0 数据库升级后需执行一次 `make refresh-fundamentals FORCE=1` 或 `python -m scripts.refresh --weekly --force` 以回补历史 `dei` 封面股本，常规非 `--force` 周刷仍按 `facts_synced_accn` 跳过避免多类股重复拉取）；可选 `TB_ENABLE_YAHOO_ESTIMATES=1`（默认关闭）拉取 Yahoo `earningsTrend` 仅写 `estimate_snapshots(source='yahoo')` 并标 `非官方` | 点时 `filed <= as_of` 季度/重述事实与单类股封面股本（`BuiltBasket.unverified_after_filing_members` 仅机械标出最新交易日晚于其最近一次 SEC 申报日的全部加权成员，即常规财报空窗期内常态触发，无法自动探测两次申报之间尚未入报的拆股），供页 6 无状态估值、`tb valuation facts` 与 `basket-v2` 市值加权消费 | 每日盘后检查观察池新 `submissions`（配置 `SEC_USER_AGENT` 时由 `refresh-job.sh` 自动执行）+ 每周六 10:00 全市场扫描（`--weekly`）+ 按需 `make refresh-fundamentals` / `--reconcile-edgar` |
| 美元兑台币 | Yahoo 外汇 `TWD=X`（`USDTWD`） | 供非美元报表 ADR 按通用 FX 换算每份 ADR 美元口径，见 [估值](valuation.md) | 随日线更新 |
| 大中小单资金分布（盘中大单/主动流向代理） | 长桥命令行 `longbridge capital`（默认透传 `LONGBRIDGE_REGION=global`，复用 `LONGBRIDGE_REGION=global longbridge auth login --auth-code` 登录） | 分层优先级清单（`daily_flow_plan` / `daily_flow_symbols`，统一 `.`/`-` 规范去重，总量硬上限 `DAILY_FLOW_MAX = 250` 仅截断尾部）：**Core 层（阻断门禁）**= 核心指数/信用/美债 ETF（`SPY / QQQ / IWM / RSP / HYG / TLT`）+ 去重 `SECTOR_ETFS` + 活跃 `watchlist` 美股/ETF；**Tail 层（单只非认证失败记 `non_blocking` 不阻断日刷退出码）**= 全部 `BASKET_MEMBERS` 成员 + `INDUSTRY_PROXY_MEMBERS` 成员 + SSGA 板块 ETF 前 10 大美股持仓；**严格标注为盘中大单/主动流向代理（`block_active_flow_proxy`），绝不冒充 ETF 一级市场官方申赎净流入** | 每日 07:00 定时（随轻量日刷一起） |
| 期货 COT 机构持仓（`ES / NQ / GC / ZN / DX`） | CFTC 官方免费 Legacy Futures Only Open Data API（`publicreporting.cftc.gov/resource/6dca-aqww.json`，无需 API Key，零 FMP 配额消耗），写入 `cot_snapshots` | 标普 500（`13874A`）、纳斯达克 100（`209742`）、黄金（`088691`）、10 年美债（`043602`）、美元指数（`098662`）近 4 年周度非商业持仓 | 每日定时、"更新数据"按钮、`make refresh`、每周六 `--weekly`（首次回补 4 年，后续增量 35 天重叠；失败保留旧快照） |
| 13F 机构持仓、内部人交易（历史按需） | FMP（显式 `--source auto/fmp` 按需） | 自选股票的季度机构持仓和内部人申报 | 按需调用，口径见 [仓位与机构](positioning.md) |
| 财报公布日 | **Nasdaq 公开日历 JSON（v2.4.2b，非官方）**：按未来 21 天工作日查询，记录 `BMO`/`AMC` 时段与 `confirmed`/`estimated` 状态，失败保留旧日历 | 未来约三周的公布日（标 `source='nasdaq'`） | 每日默认 `make refresh`（非阻塞，零 FMP） |

**跟踪范围与新鲜度 SLA 门控（v2.4.2a）**：
- 日常 `make refresh`（配置 `MASSIVE_API_KEY` 时自动走 `--source massive`，否则 `--source yahoo`）刷新核心日线/宏观日线、FRED、CBOE、CFTC 与长桥大单资金分布；`make refresh-spx` 增量补齐全部当前活跃标普 500 与自建科技篮子日线；每日 `08:15` 与 `13:15 Asia/Shanghai` 的 `--catchup` 任务幂等补拉滞后或超 SLA 的日线、CBOE IV 与日度 FRED 序列（全部新鲜时 0 次外部请求），并自动从 `dataset_freshness` 清理已退役/移出活跃成分表的僵尸键（绝不删除历史 `daily_bars`）。
- **拆股自愈与断点隔离**：跨源拼接须通过重叠日容差校验（价格 ≤0.3%、利率 ≤2bp）；触发偏差时查询 Yahoo `events=split`，若拆股比例（±1%）可解释则原子 `replace_bars` 全量重写并解除隔离；若无拆股事件可解释，则保留库内旧数据不动并写入 `dataset_freshness.state = 'quarantined'`。
- **SLA 驱动退出码**：`scripts/refresh.py` 按实际美股交易日历（内置 NYSE 法定节假日表，周末与美股休市不误报；多日全源中断时 `expected_session` 照常推进不静默失灵）评估 5 组新鲜度（日线 1 交易日 / 宏观 Yahoo 1 交易日 / FRED 日度 2 交易日·周度 NFCI 7 交易日 / CBOE IV 1 交易日 / CFTC 8 交易日），任一受控组超 SLA 或处于 `quarantined` 即以非 `0` 退出。

FRED 序列统一注册于 `backend/app/data/fred.py` 的 `SPECS`（含原始单位、频率、因果发布滞后规则、修订策略与 `events_eligible` 白名单标志），存入 `series_points`（不新增 SQLite Schema 迁移）。公开 CSV 中缺失的观测是 `.` 或空字符串，均不入库；任何 HTML 错页响应直接拒绝。每日与周度新鲜度检查均按因果发布滞后（`T+0` / `T+1` / H.4.1 周五 / NFCI 周三）评估；`IOER` 历史补齐（`<= 2008-10-16` 且 `>= 2021-07-28`）后永久标记 `ok` 且不再发起外部 HTTP 请求；`NFCI` / `ANFCI` / `NFCILEVERAGE` 因每周重估全历史，每次刷新全量 upsert 覆盖历史修正值。`HY_OAS` 公开 CSV 只返回近 3 年数据，`upsert_series` 只增不删保证早期已落库的历史行绝不被清除。

## 本机历史导入

`make import-legacy` 一次性导入，以只读方式打开旧数据（SQLite 用 `mode=ro`），不在旧目录写任何文件。旧数据路径不内置默认值：用 `--panel` / `--workstation` 传入（经 `make` 调用时设环境变量），或设环境变量 `TRADINGBOARD_LEGACY_PANEL`（面板目录）/ `TRADINGBOARD_LEGACY_WORKSTATION`（4192 的 `watchlist.sqlite3`），命令行参数优先；两者缺任一时报错退出并提示缺哪个。

| 来源 | 处理 |
| --- | --- |
| 旧项目 `data/fmp_sp500_panel/v2`（504 个代码，至 2026-09-04，含成交量） | 文件中的 OHLC 已含分红调整，另有 `adjustment_scale`（调整后 ÷ 未调整），除以它还原为拆股调整价格。成交量保留。导入后标记为已有完整历史 |
| 4192 正式库 `watchlist.sqlite3`（23 个代码） | 已是拆股调整价格，成交量大多为空。只导入面板没有的代码（SPX、NDX、SOXX、TSM、NBIS、CRWV），这些只有近一年，首次更新时由 FMP 补齐完整历史 |
| 旧项目 `.local/s1-daily-live` | **不导入**：价格含分红调整，且没有可还原的系数。它独有的 SMH、QQQ 由 FMP 获取 |

面板与 4192 重叠的代码，逐日比对收盘价，差异超过 0.1% 的会在导入报告中列出。2026-11-06 实际导入：510 个代码、1,987,916 根日线；比对 30,747 个重叠收盘价，没有超过 0.1% 的差异。

## 更新规则

- 每日定时：launchd 在每周二至周六北京时间 07:00 依次运行 `make refresh` 与 `make refresh-spx SOURCE=longbridge`（美东夏令时为前一日 19:00，冬令时为 18:00，均在收盘数据定稿之后），即使前一步存在单只失败仍会继续补齐 SPX 成分股并保留非 0 退出码。电脑休眠错过时间时，唤醒后补跑一次。日志写入 `data/logs/refresh.log`。配置在 `ops/launchd/`，用 `make schedule-install` 安装、`make schedule-uninstall` 卸载。
- 每次更新覆盖整个跟踪范围。每个代码单独记成功或失败，互不影响；失败时该代码已存的数据不变。
- 更新同步执行，结果逐项在响应里返回：`updated`（有新 K 线）、`unchanged`、`revised`（历史被修订后整段重取）、`failed`（附原因）。
- 取数范围：
  - 没有数据，或已存历史起点晚于 2010-01-31 且还没取过完整历史：从 2010-01-01 取完整历史，并记录 `full_history_at`。
  - 其余情况：从最后一根往前 7 天开始取，用重叠部分核对历史是否被修订。
  - 重叠部分收盘价差异超过 0.1%（例如拆股后重算）：对无拆股的指数/利率/外汇/商品标的改用 `store.replace_bars_from` 从新拉取起点覆写，**永久保留 `make backfill-macro-history` 补齐的 2010 年前历史**；对可拆股的股票/ETF，按 `min(已存最早日期, 2010-01-01)` 整段重取对齐（FRED 宏观利率强制切源亦采用 `replace_bars_from` 不删 pre-2010）。
- **1990+ 零断层前置历史回补（`make backfill-macro-history` / `app/actions/backfill.py`）**：幂等追加回补 2010 年前长周期宏观与指数日线（FMP 分段回补 `SPX`/`SPY`/`DJI`/`RUT`/`VIX`，FRED 官方免费回补 `NDX`(`NASDAQ100`)/`US10Y`/`US3M`/`US30Y` 仅收盘平棒且严格 `volume=None`，FRED 序列前置补齐 `US2Y` 1986+ / `REAL10Y` 2003+，并支持可选 `CSV_DIR` 只读导入本地 `<SYMBOL>.csv`）。写入前强制核验至少 5 个重叠边界日（价格 ≤0.3%、利率 ≤0.15pp），校验通过后**仅前置写入 `< 现有最早日期` 的历史行**，绝不覆写 2010+ 行或 `US2Y` 的 CNBC T+0 尾部。
- 纽约时间 17:00 之前，当天的 K 线不入库，避免存入尚未收盘的数据。
- 名称为空的代码，用 FMP `profile` 补上名称。
- `make refresh-spx` 防 429 级联雪崩与断点续传机制：
  - 优先对齐已存 ≥260 根历史的标的（`OVERLAP_DAYS = 7` 天增量），新股/不足 260 根历史的首次回补默认单次上限 `--backfill-limit 25`（可用 `--max-symbols` 控制单批总数）；
  - `source=auto` 下仅在增量且滞后 ≤5 交易日时探测 1 次 FMP `/eod-bulk`（每次 1 个请求获取当日全市场拆股调整日线；遇到 `402/403/404/429` 立即熔断零浪费）；逐只 FMP 请求受进程内令牌桶（`TokenBucket`）限速，一旦触发 `402/429` 立即全局切换长桥；
  - 长桥回退严格单 worker 串行执行（带请求间隔），遇到 `AuthError` 立即中止全批，连续 5 次非复权类失败触发熔断；每 10 只定期 `conn.commit()` 落盘，下次重跑自动跳过已对齐 `SPY` 最新交易日的标的。
- 打开页面、切换页面都不触发任何外部请求。
- 长桥资金分布：只能取当天数据，所以要在美东收盘后、下一交易日开盘前保存；漏存的日子标为缺失，不补造。每日 07:00（北京时间）的定时任务正好在美东收盘后、下一交易日开盘前，资金分布随它一起保存，按美东交易日记日期。Core 层或认证过期失败时以非 0 退出并列出失败代码；Tail 扩展层（篮子/代理/SSGA 前 10，剔除现金/非美股占位符）单只非认证失败记为 `non_blocking` 局部告警，不阻断主流程；触达 `DAILY_FLOW_MAX = 250` 时日志显式打印 `capped_at=250`。

## 接口与表

| 接口 | 用途 |
| --- | --- |
| `POST /api/data/refresh` | 零 FMP 刷新整个跟踪范围（配置 `MASSIVE_API_KEY` 时默认 Massive，否则 Yahoo v8 + FRED + CBOE + CFTC）、物化自建篮子、更新 `dataset_freshness` 并递增 `meta.generation`；返回每个代码的结果 |
| `POST /api/data/refresh/symbols` | 单票/小批量个股按需补拉（单次 `1–5` 只，可选 `scopes: ["bars", "edgar", "calendar"]`，请求体 `extra="forbid"`）：新票优先走 Massive `/v3/reference/tickers/{sym}` 校验有效个股（无 Key 时回退 Yahoo `meta.instrumentType == "EQUITY"`）；若上游明确返回非个股或 404，自动回滚 0 根 K 线的 `watch` 条目并重分类已知 ETF/清理孤立 404 记录；瞬态 429/网络错返回 `failed` 且绝不回滚；逐项返回 `status`、`bars_status`、`edgar_status`（未配 `SEC_USER_AGENT` 诚实记 `skipped`）与 `calendar_status` |
| `GET /api/status` | 极轻只读状态接口：返回当前 `meta.generation`、最新 `SPY` `as_of`、`generated_at`、缓存条目/字节数，以及完整 `freshness`（`expected_session`、固定 5 组汇总 `groups[]` 与仅列异常/隔离/缺失项的 `stale[]`） |

各页面的具体数据截止日仍包含在各自页面接口里；`GET /api/screens/*` 与 `GET /api/status` 全量使用只读连接（`PRAGMA query_only = ON`）与 Memo v2 预序列化缓存（支持 `ETag`/`304` 与 `GZip`）。

| 表 | 内容 |
| --- | --- |
| `meta` | 键值元数据（Migration #14 引入单调递增 `generation` 计数器，供读缓存失效与前端同步） |
| `dataset_freshness` | Migration #15 新鲜度与隔离账本（`dataset_key`、`dataset_group`、`source`、`as_of`、`sla_sessions`、`state`、`last_error`、`updated_at`） |
| `longbridge_symbol_budget` | Migration #15 长桥 30 日去重标的备用额度账本（上限 120，仅服务核心 ETF/观察池/篮子） |
| `financial_facts` | Migration #16 SEC EDGAR 归一化点时 GAAP 事实表（保留全部 `(accn, filed)` 版本，供 `domain/edgar_facts.py` 零 I/O 还原季度与重述视图） |
| `edgar_submissions` | Migration #16 SEC EDGAR 申报追踪表（记录 `cik`、`latest_accn`、`facts_synced_accn` 与 `is_ifrs_20f`，仅新报表触发 `companyfacts` 拉取） |
| `instruments` | 代码、名称、类型（股票 / ETF / 指数）、`full_history_at`（何时取得完整历史） |
| `daily_bars` | 代码、交易日、开高低收、成交量、来源（`yahoo`、`longbridge`、`fmp`、`legacy:fmp_sp500_panel`、`legacy:4192`）、取得时间 |
| `series_points` | 序列代码、日期、数值、来源、取得时间（市场看板那一片建立） |
| `etf_holdings` | ETF、快照日期、成分代码、权重（板块页那一片建立） |
| `flow_snapshots` | 代码、交易日、大中小单流入流出、取得时间（板块页那一片建立） |

表结构的变更写成 `backend/app/db.py` 中 `MIGRATIONS` 的一条新语句，按 `PRAGMA user_version` 顺序执行，旧数据库启动时自动升级。

命令：`make import-legacy`（一次性导入）、`make backfill-macro-history`（1990+ 零断层前置历史回补）、`make seed`（首次写入名单）、`make refresh`（命令行更新；`make refresh SYMBOLS="MU SPX"` 只更新指定代码）、`make backup`（备份到 `data/backups/`）。云端部署暂时搁置，见 [部署](../deployment.md)。

## 完成标准

- 导入后代码去重入库，重叠收盘价与 4192 一致（已满足）。
- 跟踪范围内全部标的都有到最新完整交易日的日线（已满足：24 个标的至 2026-11-05）。
- 更新失败时，页面提示原因，旧数据不变（已满足）。
- 定时更新连续运行一周，每个交易日都有新 K 线，日志里没有失败。
- 长桥资金分布连续保存一周，每个交易日都有记录（板块页那一片）。

## 待定

- 长桥资金分布的金额单位：用旧项目 9 月存下的 16 天快照核对。
- 成交量沿用 FMP 日线的口径，图例写"成交量（FMP）"。周线成交量是该周日成交量之和；有一天缺失则整周缺失。不再单独核对盘前盘后。
