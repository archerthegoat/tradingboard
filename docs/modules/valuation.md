# 无状态观察池估值研究台（v2.3 · 规则 v2.0）

## 用户结果

彻底剥离 1.0 遗留的个人策略硬编码（个人倍数带 `BANDS`、个股特例、`play / ladder / decision / role / latest_plan` 与 `valuation_snapshots` 落盘）后，提供 **100% 只读、无状态、开源纯净** 的观察池估值事实引擎与情景反算工具：
- **事实层（`tb valuation facts` / `GET /api/screens/valuation`）**：按 4 类客观商业模式输出观察池横向对比表、5 年关键倍数历史分位、30/90 天 EPS 一致预期修正方向、近 4 季财务质检、财报倒计时，并在强周期标的出现「高 PB / 高毛利分位 + 低 PE」时**强制标红「高峰低 PE 陷阱」**。
- **情景层（`tb valuation calc --spec` / `POST /api/valuation/calc`）**：纯函数无状态反算 Bear / Base / Bull 目标价、相对现价空间、现价隐含倍数或反向 DCF 隐含增速与 3×3 敏感性矩阵，**绝不持久化任何个人论点、价格梯或仓位配置**。

观察池标的通过 CLI 参数（`--symbols` / `--symbols-file .local/...`）、HTTP 查询参数或本地自选股动态传入，仓库内文档与单测一律采用 100% 合成代号（`STOCK_GROWTH`、`STOCK_CYCLE`、`STOCK_SAAS`、`STOCK_NEW`）。

## 规则与计算（`VALUATION_VERSION = "v2.0"`）

核心纯计算位于 `backend/app/domain/valuation.py`，严格零 I/O、零 `pandas`/`numpy`、零硬编码股票代码、零未来函数（点时 `as_of` 严格过滤行情、季度财报 `filingDate`/`date`、汇率与 `estimate_snapshots`）。

### 1. 四类商业模式客观分型（支持无状态视角覆盖）

默认按客观财务与行业特征自动建议商业模式，同时允许调用方通过 `--model-override SYM=<model>` 或 `?model_overrides=` 随时无状态切换任意视角对比：

| 模式键 | 中文标签 | 合成示例 | 默认识别规则 | 核心客观指标 |
| --- | --- | --- | --- | --- |
| `growth` | 成熟盈利成长 | `STOCK_GROWTH` | 默认盈利成长标的 | 前瞻 PE（FY1/FY2）、TTM PE 与 5 年分位（20%/中位/80%）、反向 DCF 隐含 5 年起步增速（CAPM 8%–12% 折现率）、FCF Yield、SBC 占市值与占 FCF 比例 |
| `cycle` | 强周期 | `STOCK_CYCLE` | `Energy / Materials / Industrials` 或内存/大宗/航运/化工等周期子行业 | PB 5 年分位、毛利率 5 年周期分位、5 年中位净利率对应正常化 PE、PS 5 年分位与**高峰低 PE 陷阱强制标红** |
| `saas_capex` | 高增软件/高CapEx | `STOCK_SAAS` | 软件/云/网络安全/数据中心且营收同比 ≥15% 或 CapEx/营收 ≥12%；或 CapEx/营收 ≥18% 且营收同比 ≥15% | EV / NTM Sales、EV / TTM Sales、**Rule of 40**（营收同比% + FCF 利润率%）、EV / TTM EBITDA、P / OCF、CapEx 强度 |
| `new` | 新股/前瞻成长 | `STOCK_NEW` | 上市交易日 `< 2 × 252` 或近 4 季与前瞻两财年均无正 EPS | PS / EV/Sales、营收同比增速、净现金与**现金跑道**（仅近 4 季 FCF < 0 时按现金 ÷ 季均净烧钱计算；不强算无意义的负/极端 PE） |

### 2. 强周期「高峰低 PE 陷阱（`peak_low_pe_trap`）」判定

当标的归类或切换至 `cycle` 视角时，同时满足以下两类客观信号即标红 `peak_low_pe_trap = True`：
1. **周期顶点信号**：`PB 5 年分位 ≥ 75%` **或** `毛利率 5 年季度分位 ≥ 75%`；
2. **表面低 PE 假象**：`TTM PE 5 年分位 ≤ 35%` **或** 当前前瞻/TTM PE `≤ 0.75 × 正常化 PE`（按近 5 年季度净利率中位数折算的正常化盈利倍数）。

### 3. 共性近 4 季财务质检（`quality_4q`）

逐季输出最近 4 季：毛利率（%）、经营现金流（CFO）、净利润、CFO/净利润比、应收账款及同比增速 vs 营收同比增速，并给出两类客观异常提醒：
- `cfo_quality_warning`：近 4 季净利润为正但 `TTM CFO < 0.70 × TTM 净利润`；
- `ar_outpacing_revenue_warning`：最新季应收账款同比增速超过营收同比增速 `> 15` 个百分点。

### 4. SEC EDGAR 点时财报事实、拆股股本口径对齐与 5 年历史估值倍数带（Wave 2A）

- **主财报事实源（SEC EDGAR）**：`backend/app/domain/edgar_facts.py`（纯函数零 I/O）从归一化 `financial_facts` 按 `(start_date, end_date)` 天数（~90/180/270/365 天，不依赖 `fy`/`fp`，天然兼容 1 月财年末与 52/53 周财年）执行概念回退链（含银行/保险）、现金流 YTD 差分（Q2=6M−Q1、Q3=9M−6M）、`Q4 = FY − 9M` 还原、`filed <= as_of` 点时重述过滤，以及缺失 Q4 稀释 EPS 的 `NI ÷ 稀释股本` 推导（绝不相减 EPS，并显式标 `derived`）；外国私募发行人 20-F/IFRS 诚实标注暂不支持。
- **拆股股本口径对齐（`backend/app/domain/share_basis.py` · 零新增 SQLite 表）**：行情库 `daily_bars.close` 全程按最新拆股后口径复权，而 SEC EDGAR `WeightedAverageNumberOfDilutedSharesOutstanding` 仅在约 2–3 年对比窗口内按 ASC 260 追溯重述。纯域模块从同一期间跨申报的 ASC 260 股本重述（`≥ 2` 对比期一致或稀释 EPS 反向比例交叉核验，拒绝将 M&A 增发误判为拆股）提取拆股比例与已知日，通过区间求交避免多份季报重复叠乘；对未解释的经典拆股阶跃或申报冲突严格拒算并置 `null`（`basis_unverified`）；最新含股本财报申报日之后的潜在新拆股诚实标 `unverified_after_filing`。外币 ADR 历史倍数带暂标未验证并留空。
- **总额口径 5 年历史估值倍数带（`valuation_history/1`）**：`GET /api/screens/valuation` 与 `GET /api/valuation/history/{symbol}` 共享 `domain/valuation.py` 同一纯函数构建器，全部倍数严格采用**总额口径**：`PE = 拆股调整后总市值 / TTM 净利润`、`PB = 拆股调整后总市值 / 股东权益`、`PS = 拆股调整后总市值 / TTM 营收`、`EV/Sales = (拆股调整后总市值 + 净债务) / TTM 营收`；强制 4 季连续 TTM 检验（总跨度 350–385 天且季间无缝衔接，杜绝跳季求和）与 210 天财报超期门禁；负净利润、零/负净资产、负营收、负 EV 或缺失财务项严格返回 `null`（图上留空 `WhitespaceData`，绝不补零或夹断）；显式输出 `independent_quarters` 独立财季样本数，且 20% / 50% / 80% 静态分位带须同时满足 `≥ 200` 有效交易日与 `≥ 8` 个独立财季。坚持 5 年窗口与 P20/P50/P80 口径（不拉长至 10 年以规避 ASC 606/842 会计断层及超出 ASC 260 拆股重述窗）。
- **5 年自身历史估值价格带（`multiple_price_bands`，v3.2 B1）**：纯函数将既有 5 年 P20 / P50 / P80 倍数带确定性换算为美元参考价格带，仅表征「当前价格在自身 5 年历史倍数区间中的位置」（**非择时买点信号，严禁标为 `buy_zone` 或 `买点价`**）：
  - **按商业模式分发与周期陷阱抑制**：`growth` 输出 TTM PE + PS 价格带；`cycle` 优先输出 PB + PS（及按 5 年中位净利率折算的常态化 EPS 对应价格带），当 `peak_low_pe_trap = true` 或 5 年内 PE 有效交易日缺失占比 `> 30%`（截尾分布失真）时强制抑制原始 PE 价格带并说明原因；`saas_capex` 输出 EV/Sales + PS；`new` 输出 PS + EV/Sales；
  - **同股本基数恒等式与净债务零补零禁令**：价格带每股换算强制使用与当前总市值完全一致的拆股调整后股本基数，单测强制校验恒等式 `band_price(current_multiple) == current_price`（误差 `≤ 0.5%`）；`EV/Sales` 换算为 `(multiple × TTM_revenue − net_debt) / shares`，其中缺失 `net_debt` 严禁补零（修复既有 `net_debt or 0.0` 与 `CalcSpec.net_debt` 缺失补零缺陷），负 EV 严格返回 `null`；每条价格带必须附 `independent_quarters` 独立财季样本数。
- **反向 DCF 门控与敏感性区间（v3.2 B1）**：反向 DCF 求解的是「第 1 年起步增速、5 年内线性衰减至永续增速」的隐含增速（非 5 年复合年化增速），且对折现率与永续假设高度敏感。严格限定仅在 `growth` / `saas_capex` 且 TTM FCF `> 0` 且 `net_debt` 已知（不补零）时输出，并降格为次级明细卡呈现 `discount_rate ∈ {8%, 10%, 12%} × terminal_growth ∈ {2%, 3%, 4%}` 敏感性区间、SBC 调整后隐含增速及相对近 3 年营收 CAGR 的「预期差（pp）」，永不作为主标题结论。
- **可选非官方一致预期（默认关闭）**：`TB_ENABLE_YAHOO_ESTIMATES=1` 时拉取 Yahoo `earningsTrend`（含当前/7/30/60/90 天前 EPS），**严格隔离**写入 `estimate_snapshots(source='yahoo')`，绝不混入 `financial_facts`，前端全 4 视角标 `非官方`；默认关闭或拉取失败时自动降级为纯财报事实模式（前瞻 EPS 在情景沙箱中作为手动假设输入）。
- **30 / 90 天 EPS 修正**：针对当前开放财年（FY1），在 `as_of` 前 `20–45` 天（30d）与 `70–120` 天（90d）窗口内选取最接近基线快照，按 `(cur - base) / |base| × 100%` 计算变动幅度（`≥ +1%` 记 `上修`，`≤ -1%` 记 `下修`，其余 `持平`）；尚无历史跨度快照时严格返回 `null` 与说明，绝不编造。
- **影子对账**：`python -m scripts.refresh --reconcile-edgar` 对齐同一截至日比对 SEC EDGAR 与旧 FMP 快照的 TTM 营收与净利润（±1% 容差），异常如实列出不静默屏蔽。

### 5. 通用外币 ADR 汇率折算（零硬编码代码）

- 仅当财报币种非 `USD` 且 `profile.isAdr == true` 且存在对应汇率日线（如 `TWD → USDTWD`、`JPY → USDJPY`）时，自动按标准 ADR 股本比例 `{1, 2, 4, 5, 10}`（±5% 容差）核对并折算为美元口径；无法核对或缺少汇率时诚实停止估值并写入 `limitations`。

### 6. 无状态情景与敏感性计算器（`calculate_scenarios`）

支持 5 种纯函数估值法（`forward_pe`、`pb`、`ev_sales`、`ev_ebitda`、`faded_dcf`），严格校验 `bear <= base <= bull` 与有限正数约束，返回：
- Bear / Base / Bull 三情景目标价与相对现价空间（%）；
- 现价隐含指标（隐含 PE / PB / EV/Sales / EV/EBITDA 或反向 DCF 隐含起步增速）；
- 3×3 敏感性矩阵；
- 明确声明 `stateless_notice`（纯函数无状态计算，未写入数据库或个人策略配置）。

### 7. 已发布估值研究档案（`dossier/1` · `DOSSIER_VERSION = "v1.0"`）

研究实验与 LLM 推演留在外部消费工作区，结构化结论以 `dossier/1` JSON 发布至本地 gitignored 运行库（Migration #17 `valuation_dossiers`，按版本只增不改存档），由纯域 `backend/app/domain/dossier.py` 每日结合最新现价与财报事实确定性重算：
- **边界与隐私硬门禁**：Pydantic 全层 `extra="forbid"` + 64 KiB 体积上限 + 仅允许 `https://` 证据链接 + 仓位/交易指令词与本地路径黑名单（命中一律 `422`）；仅接受个股（非个股或路径代码不一致返回 `409`）；明确区分「估值研究目标价」≠「个人挂单价格梯」。
- **确定性重算（`evaluate_dossier_live`）**：
  - 复用 `domain/valuation` 同口径公式计算 Bear/Base/Bull 目标价与隐含空间（三情景概率和 `1 ± 0.001`，单调 `bear <= base <= bull`，声明目标价偏差 `> 1%` 给出警告）、概率加权目标价与 Bear→Bull 区间位置；
  - 17 项白名单指标触发器（至少 1 条 `invalidate`）严格按 `fired / armed / unknown` 评估（缺失数据永不补零，标 `unknown`），人工触发器超 `check_by` 标 `review_due`；
  - 复核新鲜度与「研究收件箱」交互（v2.7 瘦身 + v3.2 B2 增量演进）：距研究日 `> 180` 天标 `stale`；超过 `review_by`、研究日后发生财报（`earnings_calendar`：`earnings_since_research`）、`edgar_submissions` 出现晚于研究日的新 `10-Q` / `10-K` 正式申报（`filing_since_research`）或价格相对发布时漂移 `≥ 25%`（`price_drifted = true`）标 `review_due`；其余标 `fresh`。前端 `/valuation` 维持 ≤7 列按「需关注优先级」排序的研究收件箱（纳入「5 年历史带分位」列替换低信息量列，保持总列数 ≤7）与单一主切换（`观察池` / `研究归档`），支持「仅看需关注」与逐只待关注步进；单票主视图聚焦**客观宏观/板块背景条 `ValuationContext`**（在 `screens/valuation.py` 复用既有纯函数装配 `REAL10Y` 水平与分位、所属板块 ETF RRG 象限与 RS、风险灯号，严格遵守 `?as_of=` 点时截断，零主观顺逆风标签、零 `flow_regime_adj` 估值乘数、不污染 `domain/valuation.py`）、Bear/Base/Bull 实时目标价轨道与 5 年自身历史估值价格带对照、前 3 条核心论点支柱、按紧迫度排序的触发器账本及**由只增不改历史版本直接派生的 `v1 → v2 → v3` 增量演进时间轴**（保持 `schema_version = "dossier/1"` 零变更、绝不在档案 JSON 内嵌 `delta_log`，公司新闻与发展增量由外部私有 Loop c 研究 Worker 触发更新）；原始财报事实、5 年倍数带、同业对标矩阵与无状态情景计算器（支持由 5 年历史价格带一键预填 What-If 假设）收进右侧次级抽屉（`?drawer=facts|peers|calc`，兼容旧 `?tab=` 深链并按 `Esc` 分层关闭）；
  - 同业对标矩阵：复用 `dossier/1` 内 `peers.rows`（绝不新建同行表），由后端按单元格输出 `resolved_metrics` 来源（`live` / `authored` / `missing`）与 `as_of`；`in_tb = true` 同行实时负盈利或缺失财务项严格保持 `N/A`（绝不用档案旧快照掩盖亏损），仅对未启用一致预期时的前瞻指标或未入库同行展示手填快照（标 `†` 且不计入 TB 实时同业中位）。

## 数据与接口

- **只读与运行态表**：只读 `daily_bars`、`financial_facts`、`edgar_submissions`、`fundamentals`（历史回退）、`estimate_snapshots`、`earnings_calendar`、`watchlist`、`instruments`；运行态只增不改表 `valuation_dossiers`（Migration #17，仅存于 gitignored 运行库）。
- **按需与定时刷新**：`make refresh-fundamentals` 默认走 SEC EDGAR（需 `.env` 配置 `SEC_USER_AGENT`，支持 `SYMBOLS="STOCK_GROWTH"` 与 `FORCE=1`；显式 `--source fmp` 保留旧路径）；`--weekly` 执行周度 CFTC + 免费 ETF 持仓 + 全市场 EDGAR 扫描；`--reconcile-edgar` 输出 TTM 对账报告。
- **HTTP 接口**：
  - `GET /api/screens/valuation`（`operation_id = getValuationScreen`）：只读，支持 `?symbols=`、`?model_overrides=`、`?as_of=`；
  - `GET /api/valuation/history/{symbol}`（`operation_id = getValuationMultipleHistory`）：只读（走 `memo` 缓存 + `ETag/304`，零新增表），返回单票近 5 年 `PE / PB / PS / EV-Sales` 总额口径历史序列、20%/50%/80% 静态分位带、`independent_quarters`、N/A 原因计数、季度披露标记与拆股股本口径报告，支持 `?as_of=`；
  - `POST /api/valuation/calc`（`operation_id = calcValuationScenarios`）：纯无状态计算（传 `symbol` 且省略基础财务项时只读补齐库内事实，绝不写库）；
  - `GET /api/valuation/dossiers`（`?state=&include_archived=&as_of=`，摘要项含 `price_drifted` 与各类新鲜度/触发计数）、`GET /api/valuation/dossiers/{symbol}`（同业行含 `resolved_metrics` 逐格来源与 `as_of`）、`GET /api/valuation/dossiers/{symbol}/versions[/{version}]`、`POST /api/valuation/dossiers/validate`（无状态试算）、`PUT /api/valuation/dossiers/{symbol}`（`If-Match` 乐观锁 + 同 SHA-256 幂等 `200` / 新版本 `201` + 可选 `TB_WRITE_TOKEN`）、`DELETE /api/valuation/dossiers/{symbol}`（默认软归档，`?purge=true` 硬删）；
  - **观察池个股生命周期与单票补拉（v2.5-3b）**：`POST /api/watchlist` 强制仅收个股（`kind != 'stock'`、属于 `NON_STOCK_UNIVERSE` 或库内已登记为非个股一律 `409`）；`DELETE /api/watchlist/{symbol}` 仅移出活跃观察池，完整保留已发布研究档案、`financial_facts` 与历史 `daily_bars`；新增 `POST /api/data/refresh/symbols`（单次上限 5 只，可选 `bars / edgar / calendar`），新票优先走 Massive `/v3/reference/tickers/{sym}` 校验个股类型（无 Key 时回退 Yahoo `meta.instrumentType`），确认为 ETF/指数/404 时自动回滚 0 根 K 线的自选条目（遇到 429 等瞬态错误绝不误回滚）。
- **标准只读 CLI**：`tb valuation facts`、`tb valuation calc --spec <file.json>` 与 `tb valuation dossier {list|get|history|validate}`（详见 [cli.md](cli.md)）。
