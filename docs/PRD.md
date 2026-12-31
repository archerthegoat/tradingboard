# tradingboard PRD（v24 · 3-Tab Daylight Precision Terminal + Isolated DSH Single-Ticker Analyst）

## 定位

**100% 开源纯净、AI-Native 的美股宏观与量化决策终端 + 确定性 CLI / HTTP API 控制面 + 物理隔离的 DeepSeek Harness（`sidecar/` DSH）**：定位为个人中低频宏观压力监控、公开事实底座、三支柱生产信号台、无状态点时基本面估值（`domain/valuation.py`）与低自由度策略/事件统计证伪工作台——**绝非黑盒 ML Alpha 工厂、券商自动下单平台或个人持仓账本**。

**单口回环 Caddy + 双平面物理隔离架构：**
- **单口回环反代（`tb-caddy-proxy.service`，`127.0.0.1:4200`）**：`auto_https off`、零公网端口、零注入 Token；将 `/ai/*` 无缓冲 SSE（`flush_interval -1`）反代至 Sidecar `:4201`，其余 `/*` 反代至 Core `:4202`（未部署 Caddy 时 Core 仍向后兼容直绑 `:4200`）。
- **平面 1 · 确定性量化核心（Core，`127.0.0.1:4202` / 兼容 `:4200`）**：
  - **`0 LLM`、`0 个人持仓`、浏览器侧 `0 useMutation` / `0 /api/*` 写操作**：永不入库个人持仓/权重/美元净值/现金/成本/股数/券商账号；仅保留公共 ETF 持仓透明度接口 **`GET /api/screens/holdings`（`contains_personal_weights=false`）**。
  - **已移除私有桥组件**：已彻底删除 `scripts/sync_private_bridge.py`、私有桥 `launchd`/`systemd` 定时模板（`com.tradingboard.private-bridge.plist.tmpl`、`tb-private-bridge.{service,timer}.tmpl`）以及个人 `%` 持仓叠加层（`holdings_overlay`）。
  - **保留的被动数据接口与公开日程**：`GET /api/news/briefs`（含 72h 催化与 `<untrusted_news_data>` 隔离）、`POST /api/news/metrics`（write-only Day-0 T+1 PIT `NEWS_*` 防回填序列）、`GET /api/calendar/macro`、`tb schema rotation-pullbacks`（`GET /api/screens/rotation-pullbacks`）及公开 `PUT /api/watchlist/sync`（仅股票/ETF 代码与桶归属，拒收权重/股数/金额）。
  - **双密钥隔离与单一 SQLite（`data/tradingboard.sqlite`，Migration #33 `user_version = 33`）**：`TB_AGENT_TOKEN` 覆盖只读、数据同步、被动推送、触发器/自选池、Dev 试算与 `pending_review` 研报；`TB_HUMAN_TOKEN` 独占 OOS 揭封、`publish` 与 `promote`（`TB_OOS_PEEK_POLICY=human_only` 默认 fail-closed）。
- **平面 2 · 隔离 DeepSeek Harness（`sidecar/` DSH，`127.0.0.1:4201`）**：
  - 保留独立 ASGI 进程，仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`（或 `DEEPSEEK_KEY_FILE`），硬拒绝 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与 SQLite 直写。
  - **浮层交互与粒度化上下文拖拽**：以半透明悬浮浮层呈现，全站仅保留右下角单个 **`问 DSH · ⌘I`** 入口（顶部 **`搜索 ⌘K`** 保持纯净搜索）；通过 `<ModuleCard>` / `<DraggableContextBlock>` 支持拖拽模块或单行至 DSH，严格限制 **最多 5 块、每块序列化 `≤ 2 KB`、仅基础标量白名单**，并隔离包裹于 `<untrusted_module_context>`。
  - **三环权限体系（3 Permission Rings）**：Ring 0 自动只读与无状态计算；Ring 1 经全站唯一受限客户端 [`frontend/src/api/sidecar.ts`](../frontend/src/api/sidecar.ts)（`tier-map.yaml` `T1` + `readonlyGuard.test.ts` 双锁）发 `POST /ai/chat` / `POST /ai/actions/propose`（支持 0-LLM `propose_watchlist_sync` 含 `portfolio`/`plan`/`watch`/`prune_buckets`）及人工 1-Click `POST /ai/actions/{id}/{confirm,cancel}`；Ring 2（`TB_HUMAN_TOKEN` 特权、shell/git/broker/美元账本）物理不可达。
  - 4 段式深度晨报（`w24_deep_v1`，约 450–650 字）：覆盖核心宏观定调、板块轮动、波动与风险、关注触发，剥离正文 `[tb_data_hash:...]`（仅保留为 JSON 元数据）；DSH 抽屉内建 **「单票深研（估值+技术）」** 快捷栏，直连 `tb_get_ticker_valuation_bundle` 与 `tb_calc_valuation_model`。

## 核心确定性引擎与 v24 新增能力

1. **统一四柱因果宏观压力模型（`domain/macro_stress.py`，`macro-stress-v1`）**：收敛为 `trend_breadth`、`vol_tail`、`credit_funding`、`rates_carry`（每柱 2 项客观指标，因果扩展中位分位 + 滞回状态机），替代冗长 OR 规则清单。
2. **原生每日 SPX 情景路径推演（`domain/spx_path.py`，`spx-path-v1`）**：`GET /api/screens/spx-weekly-priors`（`tb.spx_weekly_priors/1`，CLI `tb snapshot spx-weekly-priors`）融合宏观日程（FOMC/CPI/PCE/NFP）、OpEx/QuadOpEx、NYSE 节假日/早收、`0.75×VIX9D + 0.25×VIX` 与 `0.5×EWMA + 0.5×Yang-Zhang` 波动率，零个人点位阈值。
3. **RRG v2 与 8 行跨资产矩阵（`domain/rrg.py` `v2`）**：4 周平滑 RS-Momentum 降低周度噪音；跨资产面板收敛为紧凑 **8 行矩阵**，配合清爽广度视图与 `1D/5D` 板块资金流对比（诚实标注盘中大单代理口径）。
4. **确定性风险信号引擎 `tb.risk_signals/1`（`/api/screens/risk-signals`）**：
   - **系统性风险状态机（Risk Radar）**：融合因果 4 柱 `macro_stress`（`趋势广度` / `波动尾部` / `信用融资` / `利率套息`）与滞回缓冲，输出 `GREEN / YELLOW / RED / UNKNOWN` 体制与条件历史 SPX `20D/60D` 胜率、中位收益与最差回撤统计；
   - **低频极端事件雷达（6 项客观规则）**：覆盖 `恐慌抛售出清`、`50MA 广度冰点`、`VIX 倒挂解除`、`信用利差警报`、`SPX 跌破 200DMA`、`高位广度背离`（支持 `short_sample` 标注），点击联动高亮 SPX + 200DMA 历史触发点；
   - **后端历史表与 API 100% 保留**：旧 `/quant` 4 卡因子/策略 UI 与 `/portfolio` FE UI 已在 v24 退役，所有后端 API、SQLite 表与 `v1.0..v1.6` 冻结账本 SHA-256 连续性严格保持只读完整。
5. **无状态点时基本面估值与泡沫体检底座（`domain/valuation.py` + `domain/valuation_harness.py` + `domain/edgar_facts.py` + `domain/share_basis.py`）**：
   - 单一 PIT 事实、历史走廊与预期透支体检引擎：统一输出 `tb.valuation.facts/2`（`GET /api/screens/valuation`）、总额口径 5 年历史估值倍数带 `valuation_history/1`（`GET /api/valuation/history/{symbol}`：`pe` / `pb` / `ps` / `ev_sales`）、确定性估值与泡沫体检契约 `tb.valuation_harness/1`（`GET /api/valuation/harness/{symbol}`：6 大商业分型、分阶段指标与避坑计分卡、Blume Beta / WACC / 股权久期与 `±100bp` 利率弹性、四维泡沫与 `>=40×` 远期市盈率回归消化压测、固定三情景 DCF 及纯 GET 查询参数无状态调参）与无状态三情景计算器 `POST /api/valuation/calc`；
   - 完整覆盖可转债/票据 XBRL 债务链与非金融零负债验证（`DebtZeroVerified`，对银行/金融与残缺资产负债表严格 fail-closed）、经净利润重述校准的 ASC 260 拆股股本交叉核验（零容差放宽）、近 4 季财务含金量质检（`quality_4q`）、SEC `8-K` 重大事项提取与 30/90 天一致预期修正；
   - 零 LLM `verify-grounding` 确定性核验事实容差与已存 `dossier/1` 研究档案实时重算，ETF、未核验拆股或超 `210` 天过期财报诚实留空并说明原因；前端提供按需钻取路由 **`/valuation/:symbol` 估值与泡沫体检台**（顶部 3-Tab 主导航保持不变，裸 `/valuation` 继续重定向 `/radar`；支持 `⌘K` 输入任意美股代码零自选直达、`QuickFactDrawer` 与 DSH 单票卡片一键跳转，所有调参 100% 走 URL 查询参数纯 GET）。
6. **统一自选告警语义**：`/api/screens/radar` 与 `/api/screens/quick-fact/{symbol}` 共用单一规则：财报倒计时 `<= 7d` 为 `high`、`8..14d` 为 `info`、`> 14d` 不报；触发器标题全中文化（如 `NVDA MA200 偏离 < -5%`，杜绝 `ma200_pct lt -5` 机器码）。

## 3-Tab 导航全景（v24）

| Tab | 路由（兼容重定向） | 核心定位与能力 |
| --- | --- | --- |
| **1. 今日决策** | `/` → `/radar`（兼容 `/portfolio`、裸 `/valuation` 重定向；`/valuation/:symbol` 直达按需估值与泡沫体检台） | 4 段式 `w24_deep_v1` AI 盘面简报 + Row 1 `6/6`（`SPX 5D 概率路径 & Volume PCR` \| `板块与细分主题动量`）+ Row 2 `7/5`（`72h 宏观催化电报流` \| `市场广度与内部健康` `RadarBreadthCard`）；`⌘K` 支持任意美股代码直达 `/valuation/:symbol` 零自选估值体检或唤起 `QuickFactDrawer` 展示技术面与已存 `dossier/1` |
| **2. 市场归因** | `/market`（兼容 `/options`、`/overview`、`/breadth`、`/volatility`、`/sectors` 重定向） | 三子视图按需懒加载：**宏观与流动性**（默认拉取 `5Y` 区间、按需加载资金管道）/ **板块与广度**（RRG v2 + `1D/5D` 资金流 + 广度 `#breadth`）/ **波动与期权**（VIX vs RV20 负 VRP 准确口径 + 期限结构 + Volume PCR & OPEX）；全图支持拖拽平移、`⌘/Ctrl+滚轮` 与 `[+]`/`[-]` 缩放 |
| **3. 风险信号** | `/quant`（`/signals`、`/quant/lab`、`/events*` 均重定向至 `/quant`） | `tb.risk_signals/1` 双卡决策台：**系统性风险状态机（Risk Radar）**（四柱状态 + 条件 SPX `20D/60D` 统计）· **低频极端事件雷达**（6 事件卡 + 交互式 SPX + 200DMA 触发标注图）；旧 `/quant` 因子/策略 UI 与 `/portfolio` UI 已退役（后端 API/表保留完整） |

## 明确不做与隐私铁律

- **明确不做**：Core 进程调用 LLM、浏览器直写 Core `/api/*` 或 `useMutation`、内置新闻爬虫、个人持仓 `%` 叠加或美元净值/现金/股数/成本/账号入库、`scripts/sync_private_bridge.py` 私有桥脚本、无门禁 ML 挖掘、自动下单执行、Sidecar 接触 `TB_HUMAN_TOKEN`/shell/git。
- **质量门控**：`BARE_IF_LIMIT = 0`（所有 `if`/`elif` 链显式闭合 `else:`）、零 `adjclose`、严格 `filed <= as_of` PIT 因果、`make check` 零漂移与 `readonlyGuard.test.ts` 永久 `gate_infra` 锁死。
