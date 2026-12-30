# tradingboard PRD（v17 `/max` · 4-Tab Daylight Precision Terminal + Isolated DSH）

## 定位

**100% 开源纯净、AI-Native 的美股宏观与量化决策终端 + 确定性 CLI / HTTP API 控制面 + 物理隔离的 DeepSeek Harness（`sidecar/` DSH）**：定位为个人中低频宏观压力监控、公开事实底座、三支柱生产信号台、轻量 `val-lite` 估值与低自由度策略/事件统计证伪工作台——**绝非黑盒 ML Alpha 工厂、券商自动下单平台或个人持仓账本**。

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
  - 精简晨报（`w17_clean_v3`）：仅输出「**盘面定调**」与「**板块与波动异动**」2 段，显式涵盖 11 个标准 `XL` 板块与主题中文标签，剥离正文 `[tb_data_hash:...]`（仅保留为 JSON 元数据）。

## 核心确定性引擎与 v17 新增能力

1. **统一四柱因果宏观压力模型（`domain/macro_stress.py`，`macro-stress-v1`）**：收敛为 `trend_breadth`、`vol_tail`、`credit_funding`、`rates_carry`（每柱 2 项客观指标，因果扩展中位分位 + 滞回状态机），替代冗长 OR 规则清单。
2. **原生每日 SPX 情景路径推演（`domain/spx_path.py`，`spx-path-v1`）**：`GET /api/screens/spx-weekly-priors`（`tb.spx_weekly_priors/1`，CLI `tb snapshot spx-weekly-priors`）融合宏观日程（FOMC/CPI/PCE/NFP）、OpEx/QuadOpEx、NYSE 节假日/早收、`0.75×VIX9D + 0.25×VIX` 与 `0.5×EWMA + 0.5×Yang-Zhang` 波动率，零个人点位阈值。
3. **RRG v2 与 8 行跨资产矩阵（`domain/rrg.py` `v2`）**：4 周平滑 RS-Momentum 降低周度噪音；跨资产面板收敛为紧凑 **8 行矩阵**，配合清爽广度视图与 `1D/5D` 板块资金流对比（诚实标注盘中大单代理口径）。
4. **策略验证协议 `strategy-proto-v1.6`、`cs_factors` 与 `tb.production_signals/2`（D2 Option A）**：
   - **P1 尾部风险体制**：基于因果 4 柱 `macro_stress`（3 日进 `RED` / 2 日退滞回）；在 `strategy-proto-v1.6` 晋升前仅输出描述性体制标签（`descriptive_only=true`，不输出未验证 `%` 仓位）；
   - **P2 指数趋势票档**：`SPX` / `QQQ` 固定低自由度 `TSMOM`（21/63/252 日票档）；晋升前同样仅输出客观票档与翻票价；
   - **Tier A 板块截面领跑（替代已退役 P3 影子）**：基于 `cs_scores` 的 `F1_MOM + F2_LOW_RISK` 行业中性打分排名；
   - `/api/screens/production-signals`（`tb.production_signals/2`）直驱 `/radar` 顶部定调槽与 `/quant` 信号台；Events 验证栈与 Monte Carlo 已退役，保留全部历史 SQLite 表与 `v1.0..v1.5` 冻结账本 SHA-256 连续性（`Migration #36`）。
5. **纯 EDGAR + 宏观轻量估值引擎 `val-lite`（`domain/val_lite.py`，`v1`）**：
   - 统一单主倍数（TTM 稀释 EPS `> 0` → `pe`，否则 `ev_sales`），零 LLM、零关键词商业模式分类；
   - 7 项指标：`primary_multiple` + 5Y PIT 分位（`filed <= as_of`）、归一化 `E/P%` 与利润率周期分位、扣 SBC `owner_fcf_yield_pct`、相对 `REAL10Y` & `SPX_CAPE` 的 `macro_rel_excess_yield_pct`、Reverse-DCF 隐含增速差 `priced_in_gap_pct`、基本面动量（营收 YoY + 毛利率 4QΔ）、净债/EBITDA（或 EBITDA `<= 0` 时的现金跑道季度数）；
   - 客观结论（`cheap` / `fair` / `rich` / `mixed` / `na`）+ 4 项红旗（`margin_peak` / `high_leverage` / `neg_momentum` / `sbc_heavy`）；ETF、`20-F/IFRS` ADR 与超 `210` 天过期财报诚实返回 `status="na"` 与 `na_reason`。
6. **统一自选告警语义**：`/api/screens/radar` 与 `/api/screens/quick-fact/{symbol}` 共用单一规则：财报倒计时 `<= 7d` 为 `high`、`8..14d` 为 `info`、`> 14d` 不报；触发器标题全中文化（如 `NVDA MA200 偏离 < -5%`，杜绝 `ma200_pct lt -5` 机器码）。

## 4-Tab 导航全景（v17 `/max`）

| Tab | 路由（兼容重定向） | 核心定位与能力 |
| --- | --- | --- |
| **1. 今日决策** | `/` → `/radar` | 宏观定调槽 `f(P1, P2, P3)` + 精简 DSH 日报 + 异常优先触发告警 + 催化简报 + 观察池摘要 + 待审档案 |
| **2. 自选与估值** | `/portfolio`（兼容 `/valuation` 重定向） | 0-LLM 手动自选管理（`portfolio`/`plan`/`watch` 增删改与粘贴 Diff 预览）+ `val-lite` 7 指标横向总表 + 统一中文触发器编排器 + `QuickFactDrawer` 检视 |
| **3. 市场归因** | `/market`（兼容 `/options`、`/overview`、`/breadth`、`/volatility`、`/sectors` 重定向） | 四子视图：**宏观压力**（`macro_stress` + 8 行跨资产矩阵） / **板块轮动**（RRG v2 + `1D/5D` 资金流 + 广度） / **波动与路径**（`spx-path-v1` + 期权 IV 期限结构） / **流动性详情** |
| **4. 量化工作台** | `/quant`（单页 4 卡，`/quant/lab` 与 `/events` 重定向至 `/quant`） | **信号台**（已过 `v1.6` 实盘 + Tier A `F1+F2` 领跑板块 + 仅描述性 P1/P2 体制）· **截面雷达**（Tier A `clean` vs Tier B `live_rank_only`）· **因子报告**（`factor-proto-v1`）· **策略注册表**（`strategy-proto-v1.6` 候选 + 折叠旧协议归档，永久计入 DSR `M`）；Events 验证栈与 Monte Carlo 已在 v23 PR 4 退役（历史 SQLite 表只读保留） |

## 明确不做与隐私铁律

- **明确不做**：Core 进程调用 LLM、浏览器直写 Core `/api/*` 或 `useMutation`、内置新闻爬虫、个人持仓 `%` 叠加或美元净值/现金/股数/成本/账号入库、`scripts/sync_private_bridge.py` 私有桥脚本、无门禁 ML 挖掘、自动下单执行、Sidecar 接触 `TB_HUMAN_TOKEN`/shell/git。
- **质量门控**：`BARE_IF_LIMIT = 0`（所有 `if`/`elif` 链显式闭合 `else:`）、零 `adjclose`、严格 `filed <= as_of` PIT 因果、`make check` 零漂移与 `readonlyGuard.test.ts` 永久 `gate_infra` 锁死。
