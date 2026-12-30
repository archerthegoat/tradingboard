"""Centralized `tb` CLI contract registry, versioning policy, and dual `{code, label}` enums.

Every `tb ... --format json` command resolves its `schema_version` (`tb.<name>/1`),
`envelope_version` (`"1.0"`), and `stability` (`"stable"` | `"experimental"`) from this module,
and enriches its payload with machine-readable `{code, label}` enum objects (`<field>_enum`)
while keeping legacy scalar fields intact for 1 major version.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

ENVELOPE_VERSION = "1.0"
ENVELOPE_VERSION_V1_1 = "1.1"

Stability = Literal["stable", "experimental"]

COMPATIBILITY_POLICY: dict[str, Any] = {
    "envelope_version": ENVELOPE_VERSION,
    "additive_changes": "allowed_in_same_major_version",
    "breaking_changes": "require_major_version_bump",
    "deprecation_retention_major_versions": 1,
    "stability_levels": {
        "stable": (
            "Fields and enum codes are locked by golden schema fixtures; breaking changes "
            "require a major schema_version bump (/2) and 1 major version deprecation window."
        ),
        "experimental": (
            "Validates against its own `tb schema <cmd>` contract, but volatile fields may "
            "evolve before promotion to stable without locking rigid payload fixtures."
        ),
    },
    "enum_representation": {
        "shape": {"code": "ascii_snake_case", "label": "display_label"},
        "null_semantics": "Null scalar values map strictly to null (never fabricated codes).",
        "legacy_scalars": "Retained unchanged for at least 1 major version.",
    },
}


@dataclass(frozen=True)
class CommandContract:
    command: str
    schema_version: str
    stability: Stability
    aliases: tuple[str, ...]
    summary: str
    fixture_name: str | None = None
    envelope_version: str = ENVELOPE_VERSION

    @property
    def schema_id(self) -> str:
        name, major = self.schema_version.split("/", 1)
        return f"urn:tradingboard:cli:{name}:v{major}"


def _c(
    command: str,
    summary: str,
    *,
    sv: str | None = None,
    stable: bool = False,
    aliases: tuple[str, ...] | None = None,
    fix: str | None = None,
    env: str = ENVELOPE_VERSION,
) -> CommandContract:
    schema_v = sv if sv is not None else f"tb.{command.replace(' ', '.')}/1"
    stab: Stability = "stable" if stable else "experimental"
    al = aliases if aliases is not None else (command,)
    if fix is not None:
        fixture: str | None = fix
    elif stable:
        fixture = f"{schema_v.split('/', 1)[0]}.v1.schema.json"
    else:
        fixture = None
    return CommandContract(command, schema_v, stab, al, summary, fixture, env)


COMMAND_LIST: tuple[CommandContract, ...] = (
    _c(
        "snapshot market",
        "客观市场状态、风险三渠道、管道摘要、读数、XL 板块与期货持仓快照",
        sv="tb.market/1",
        stable=True,
        aliases=("market", "snapshot market"),
    ),
    _c(
        "snapshot breadth",
        "SP500 内部市场广度（>=95% 门禁）、核心宽基与大小盘/攻防结构比值",
        sv="tb.breadth/1",
        stable=True,
        aliases=("breadth", "snapshot breadth"),
    ),
    _c(
        "snapshot volatility",
        "CBOE 期权 IV 曲线与分位、信用流动性、资金管道与核心 ETF 大单代理",
        sv="tb.volatility/1",
        stable=True,
        aliases=("volatility", "snapshot volatility"),
    ),
    _c(
        "snapshot sectors",
        "标准 11 板块、17 核心赛道与 7 风格相对强弱、RRG 象限轨迹与伸展分位",
        sv="tb.sectors/1",
        stable=True,
        aliases=("sectors", "snapshot sectors"),
    ),
    _c(
        "snapshot holdings",
        "公开 ETF 成分权重只读快照导出（不含任何个人持仓权重）",
        sv="tb.holdings/1",
        stable=True,
        aliases=("holdings", "snapshot holdings"),
    ),
    _c(
        "valuation facts",
        "无状态观察池原始估值事实（EDGAR TTM、5Y 倍数统计、财务质检与 EPS 修正）",
        sv="tb.valuation.facts/2",
        stable=True,
        aliases=("valuation facts", "facts"),
        fix="tb.valuation.facts.v2.schema.json",
    ),
    _c(
        "valuation calc",
        "纯函数无状态估值三情景与敏感性矩阵反算",
        stable=True,
        aliases=("valuation calc", "calc"),
    ),
    _c(
        "valuation dossier list",
        "已发布估值研究档案列表与实时空间/触发状态",
        stable=True,
        aliases=("valuation dossier list", "dossier list"),
    ),
    _c(
        "valuation dossier get",
        "指定个股估值研究档案全文与实时重算视图",
        stable=True,
        aliases=("valuation dossier get", "dossier get"),
    ),
    _c(
        "valuation dossier history",
        "指定个股估值研究档案历史版本索引",
        stable=True,
        aliases=("valuation dossier history", "dossier history"),
    ),
    _c(
        "valuation dossier validate",
        "无状态校验并试算本地 dossier/1 JSON 文件",
        stable=True,
        aliases=("valuation dossier validate", "dossier validate"),
    ),
    _c(
        "legacy check",
        "严格只读（mode=ro）核查本地可选历史数据源覆盖率与重叠一致性",
        stable=True,
        aliases=("legacy check", "legacy"),
    ),
    _c("warm", "通过本机回环 HTTP 串行预热全站页面与状态缓存", stable=True),
    _c(
        "momentum scan",
        "v4/v5 质量动量榜、机构卫生过滤与周度增量发现（实验契约）",
        aliases=("momentum", "momentum scan"),
    ),
    _c(
        "event-backtest",
        "声明式点时事件流前瞻回测与实时判定（实验契约）",
        sv="tb.event_backtest/1",
        aliases=("event-backtest", "events"),
    ),
    _c(
        "strategy backtest",
        "声明式策略 Dev 描述性回测（严格只读、物理截断于 OOS 封存日之前，实验契约）",
        aliases=("strategy backtest", "strategy-backtest"),
    ),
    _c(
        "strategy signal",
        (
            "读取策略目标暴露信号 target_exposure/1（严格只读，da"
            "ta 与 HTTP /signal 规范 JSON 逐字节等价，实验契约）"
        ),
        aliases=("strategy signal", "strategy-signal"),
    ),
    _c(
        "data status",
        "查询数据库 generation、as_of 与数据集分组新鲜度摘要（双通道 --db / --api，v4 控制面）",
        aliases=("data status", "status"),
        env="1.1",
    ),
    _c(
        "data stale",
        "查询全部滞后、隔离或缺失数据集明细（支持 --group 过滤与双通道 --db / --api）",
        aliases=("data stale", "stale"),
        env="1.1",
    ),
    _c(
        "ledger verify",
        "校验 event_trials 与 strategy_trials 四触发器哈希链及分红覆盖完整性（异常退出码 21）",
        aliases=("ledger verify", "ledger"),
        env="1.1",
    ),
    _c("math metrics", "无状态计算 MinTRL、水下时长 TUW、历史/修正 VaR-ES 与波动率拖累", env="1.1"),
    _c("math factors", "无状态计算 Newey-West HAC 多因子 OLS 归因与特质 Alpha", env="1.1"),
    _c("math vol", "无状态计算严格因果 EWMA、GARCH(1,1) 与波动率拖累", env="1.1"),
    _c("math cov", "无状态计算 Ledoit-Wolf 收缩协方差与相关矩阵", env="1.1"),
    _c("math pca", "无状态计算跨资产 PCA、有效独立下注数 N_eff 与吸收率", env="1.1"),
    _c(
        "math stationarity",
        "无状态计算序列平稳性（ADF、OU/AR(1) 半衰期）与自相关（ACF、Ljung-Box）诊断",
        env="1.1",
    ),
    _c(
        "math regime-matrix",
        "无状态计算 4 档波动状态稳定性矩阵与可选跨资产稳健热力图（未晋升严格截断 Dev）",
        sv="tb.math.regime_matrix/1",
        env="1.1",
    ),
    _c(
        "math cross-asset",
        "计算跨资产 ETF 的 PCA、Ledoit-Wolf 相关矩阵与因果波动率面板",
        sv="tb.math.cross_asset/1",
        env="1.1",
    ),
    _c(
        "simulate run", "运行确定性非高斯蒙特卡洛模拟（支持 5 引擎与 --save 去重持久化）", env="1.1"
    ),
    _c("simulate list", "列出已持久化的蒙特卡洛模拟快照（simulation_runs）", env="1.1"),
    _c("simulate get", "读取单条蒙特卡洛模拟快照详情", env="1.1"),
    _c("simulate compare", "对比两条蒙特卡洛模拟快照的分位数与尾险差异（B - A）", env="1.1"),
    _c(
        "data refresh",
        "刷新核心跟踪标的、宏观、IV 与持仓数据（支持 --dry-run 与双通道）",
        env="1.1",
    ),
    _c(
        "data sync-symbols",
        "按需校验并补拉 1..5 只个股的日线/EDGAR/财报日历",
        sv="tb.data.sync_symbols/1",
        env="1.1",
    ),
    _c(
        "data sync-spx",
        "增量刷新 SP500 成分与自定义主题篮子日线",
        sv="tb.data.sync_spx/1",
        env="1.1",
    ),
    _c("data catchup", "幂等补拉滞后或超 SLA 数据集", env="1.1"),
    _c(
        "data sync-weekly",
        "周度刷新任务：COT、公开 ETF 成分、EDGAR、Shiller 与分红",
        sv="tb.data.sync_weekly/1",
        env="1.1",
    ),
    _c(
        "data sync-fundamentals",
        "刷新观察池或指定个股 SEC EDGAR（或 FMP）基本面",
        sv="tb.data.sync_fundamentals/1",
        env="1.1",
    ),
    _c(
        "data sync-dividends",
        "同步拆股复权现金分红事实与覆盖区间（Yahoo v8）",
        sv="tb.data.sync_dividends/1",
        env="1.1",
    ),
    _c("data sync-flows", "抓取盘中大单/主动流向代理快照", sv="tb.data.sync_flows/1", env="1.1"),
    _c("watchlist list", "列出指数与观察池名单（零个人持仓权重）", env="1.1"),
    _c(
        "watchlist add",
        "添加个股至观察池（支持 --if-not-exists / --sync，严禁 --holding）",
        env="1.1",
    ),
    _c("watchlist star", "设置或取消观察池标的标星", env="1.1"),
    _c("watchlist remove", "从观察池移除标的（支持 --if-exists 幂等重放）", env="1.1"),
    _c("market sector", "查询单个板块/主题的 RRG 轨迹、成分分层与资金流详情", env="1.1"),
    _c("valuation history", "查询个股点时 PE/PS/PB/EV-Sales 5 年历史倍数序列", env="1.1"),
    _c(
        "valuation dossier put",
        "发布或更新个股估值研究档案（支持 --if-match 乐观锁与 --dry-run）",
        aliases=("valuation dossier put", "dossier put"),
        env="1.1",
    ),
    _c(
        "valuation dossier archive",
        "软归档个股估值研究档案（物理清除需 --purge --confirm-purge）",
        aliases=("valuation dossier archive", "dossier archive"),
        env="1.1",
    ),
    _c("events catalog", "列出声明式事件可用读数、状态与目标标的目录", env="1.1"),
    _c("events list", "列出事件版本与实时 FDR / 晋升门控状态（默认隐藏 archived）", env="1.1"),
    _c("events get", "读取单个事件版本详情与实时 OOS 检验状态", env="1.1"),
    _c("events radar", "读取三层事件雷达与正交共振面板", env="1.1"),
    _c("events timeline", "读取事件历史时间线与周期统计", env="1.1"),
    _c("events create", "创建新声明式事件草稿版本", env="1.1"),
    _c("events backtest", "对已存事件运行 Dev 描述性回测并写入报告快照", env="1.1"),
    _c("events explore", "运行事件 Protocol v2 Dev 探索试验并入账 event_trials", env="1.1"),
    _c(
        "events promote-check",
        "执行受门控的事件 OOS 晋升检验（需 --confirm-oos-peek 与 --expected-peeks-used）",
        sv="tb.events.promote_check/1",
        env="1.1",
    ),
    _c("events publish", "将通过晋升检验的事件挂出至总览（需 --confirm-publish）", env="1.1"),
    _c("events unpublish", "下线已挂出事件", env="1.1"),
    _c("events archive", "软归档非挂出态事件（保留不可篡改账本，绝不删行）", env="1.1"),
    _c("events trials", "查询 event_trials 不可篡改账本与实时 BH-FDR 汇总", env="1.1"),
    _c("strategies list", "列出策略版本与实时晋升门控状态（默认隐藏 archived）", env="1.1"),
    _c("strategies get", "读取单个策略版本详情与 OOS 检验状态", env="1.1"),
    _c("strategies create", "创建新 strategy/1 策略草稿版本", env="1.1"),
    _c(
        "strategies backtest",
        "本地只读 Dev 描述性策略回测（支持 ID / spec_hash / key / JSON 文件）",
        env="1.1",
    ),
    _c("strategies explore", "运行策略 Dev 探索试验并入账 strategy_trials", env="1.1"),
    _c(
        "strategies promote-check",
        "执行受门控的策略 OOS 晋升检验（需 --confirm-oos-peek 与 --expected-peeks-used）",
        sv="tb.strategies.promote_check/1",
        env="1.1",
    ),
    _c("strategies promote", "晋升已通过检验的策略（需 --confirm-publish）", env="1.1"),
    _c("strategies unpublish", "下线已晋升策略", env="1.1"),
    _c(
        "strategies archive",
        "软归档非晋升态策略（保留不可篡改账本与 no-delete 触发器，绝不删行）",
        env="1.1",
    ),
    _c(
        "strategies signal",
        "读取策略目标暴露只读信号 target_exposure/1（双通道 --db / --api）",
        env="1.1",
    ),
    _c("strategies trials", "查询 strategy_trials 不可篡改账本与实时 BH-FDR 汇总", env="1.1"),
    _c(
        "schema",
        "离线查询全部 tb CLI 命令契约目录、版本与稳定性级别",
        stable=True,
        aliases=("schema", "schema list"),
    ),
)

COMMANDS: dict[str, CommandContract] = {c.command: c for c in COMMAND_LIST}

# Additive experimental v6 CLI contracts registered for `tb schema <cmd>` and envelope
# resolution while preserving the locked 73-command `COMMAND_LIST` golden catalog.
EXTENDED_COMMAND_LIST: tuple[CommandContract, ...] = (
    _c(
        "valuation dossier verify-grounding",
        (
            "无状态确定性核验 dossier/1 事实容差、tb_data_hash、非空证据与 PIT 截断"
            "（支持 --db / --api，绝不写库，实验契约）"
        ),
        sv="tb.valuation.dossier.verify_grounding/1",
        aliases=(
            "valuation dossier verify-grounding",
            "dossier verify-grounding",
            "verify-grounding",
        ),
        env="1.1",
    ),
    _c(
        "events qualify",
        "两阶段事件 Dev 预筛与预算受限资格核验（仅 TB_AGENT_TOKEN，零 OOS 访问，实验契约）",
        aliases=("events qualify", "event qualify"),
        env="1.1",
    ),
    _c(
        "strategies qualify",
        "两阶段策略 Dev 预筛与预算受限 D2+MC 资格核验（仅 TB_AGENT_TOKEN，零 OOS 访问，实验契约）",
        aliases=("strategies qualify", "strategy qualify"),
        env="1.1",
    ),
    _c(
        "strategies retire-legacy",
        "非破坏性归档遗留 v1.0/v1.1/v1.2 策略并去重重复键（仅 --db，永不降 DSR M）",
        sv="tb.strategies.retire_legacy/1",
        aliases=("strategies retire-legacy",),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "strategies register-pillars",
        "幂等注册规范 P1/P2 strategy/3 候选规格（仅 --db，目标 strategy-proto-v1.6）",
        sv="tb.strategies.register_pillars/1",
        aliases=("strategies register-pillars",),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "strategies rerun-v16",
        "Dev-only 重跑单只策略（默认 #22）并按 strategy-proto-v1.6 门禁自动归档（仅 --db）",
        sv="tb.strategies.rerun_v16/1",
        aliases=("strategies rerun-v16",),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "watchlist sync-tv",
        (
            "从 TradingView TXT/CSV 导出同步 plan 与 portfolio 观察池"
            "（portfolio 优先级高于 plan，实验契约）"
        ),
        sv="tb.watchlist.sync_tv/1",
        aliases=("watchlist sync-tv", "sync-tv"),
        env="1.1",
    ),
    _c(
        "snapshot rotation-pullbacks",
        "v3.5 后排复苏 / 持续领涨板块轮动与个股健康小回调扫描（只读、零个人持仓、实验契约）",
        sv="tb.rotation_pullbacks/1",
        aliases=("rotation-pullbacks", "snapshot rotation-pullbacks"),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "snapshot spx-weekly-priors",
        "原生 SPX 未来 H 日波动路径扇形、三分支先验概率与 252D OOS 记分卡（实验契约）",
        sv="tb.spx_weekly_priors/1",
        aliases=("spx-weekly-priors", "snapshot spx-weekly-priors"),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "quant ranks",
        "最新截面因子排名、行业中性 z 分数与十分位（Tier A 可晋升 / Tier B live_rank_only）",
        sv="tb.cs_ranks/1",
        aliases=("quant ranks", "cs-ranks"),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "quant factors",
        "factor-proto-v1 截面因子评估表（F1–F6 与筛选因子，Dev-only）",
        sv="tb.cs_factor_eval/1",
        aliases=("quant factors", "cs-factors"),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "quant compute",
        "计算 Dev 区间 factor-proto-v1 评估与最新截面排名（仅 --db，零 OOS 访问）",
        sv="tb.cs_compute/1",
        aliases=("quant compute",),
        env=ENVELOPE_VERSION_V1_1,
    ),
    _c(
        "quant freeze-tier-b",
        "冻结 Tier B 周度十分位顶/底组至 SHA-256 哈希链前瞻账本（仅 --db）",
        sv="tb.cs_freeze_tier_b/1",
        aliases=("quant freeze-tier-b",),
        env=ENVELOPE_VERSION_V1_1,
    ),
)
EXTENDED_COMMANDS: dict[str, CommandContract] = {c.command: c for c in EXTENDED_COMMAND_LIST}


def _build_alias_index() -> dict[str, CommandContract]:
    index: dict[str, CommandContract] = {}
    for contract in (*COMMAND_LIST, *EXTENDED_COMMAND_LIST):
        keys = (
            contract.command,
            contract.schema_version,
            *contract.aliases,
        )
        for key in keys:
            norm = " ".join(key.strip().lower().split())
            index[norm] = contract
    return index


_ALIAS_INDEX: dict[str, CommandContract] = _build_alias_index()


def get_contract(command: str) -> CommandContract:
    """Return the registered contract for an exact canonical command name."""
    if command in COMMANDS:
        return COMMANDS[command]
    elif command in EXTENDED_COMMANDS:
        return EXTENDED_COMMANDS[command]
    else:
        raise ValueError(f"未注册的 CLI 命令契约：{command!r}")


def resolve_command(tokens: Sequence[str]) -> CommandContract:
    """Resolve short aliases, multi-token command names, or schema_version IDs."""
    joined = " ".join(" ".join(t.strip().split()) for t in tokens if t.strip()).lower()
    if not joined:
        raise ValueError("缺少命令或契约名称（可用 `tb schema list` 查看全部支持列表）")
    else:
        pass
    contract = _ALIAS_INDEX.get(joined)
    if contract is None:
        raise ValueError(f"未知命令或契约名称 {joined!r}（可用 `tb schema list` 查看全部支持列表）")
    else:
        return contract


def _parse_registry(spec: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for entry in spec.split("|"):
        left, label = entry.split(":", 1)
        if "=" in left:
            raw, code = left.split("=", 1)
        else:
            raw = code = left
        out[raw] = (code, label)
    return out


# Canonical enum registries: registry_name -> {raw_value: (ascii_snake_case_code, display_label)}.
_ENUM_TABLE: dict[str, str] = {
    "risk_state": "normal:正常|alert:警戒|high:高|unknown:数据不足",
    "risk_conclusion": (
        "calm:顺势|顺势=calm:顺势|vol_shock:情绪性波动|情绪性波动=vol_shock:情绪性波动|"
        "trend_weak:趋势转弱|趋势转弱=trend_weak:趋势转弱|correction:调整进行中|"
        "调整进行中=correction:调整进行中|credit_stress:信用压力|"
        "信用压力=credit_stress:信用压力|risk_off:多渠道同步承压|"
        "多渠道同步承压=risk_off:多渠道同步承压|全面避险=risk_off:多渠道同步承压|"
        "unknown:数据不足|数据不足=unknown:数据不足"
    ),
    "market_stance": "可以主动做=active:可以主动做|保持保守=defensive:保持保守",
    "episode_stats_status": (
        "insufficient_episodes:样本不足|not_significant:未达显著|notable:历史偏离显著"
    ),
    "market_sentiment": (
        "平稳=calm:平稳|偏警戒=alert:偏警戒|偏紧=tight:偏紧|数据不足=unknown:数据不足"
    ),
    "market_appetite": (
        "稳定=steady:稳定|转弱=weakening:转弱|下降=declining:下降|数据不足=unknown:数据不足"
    ),
    "market_concentration": (
        "集中在权重股=mega_cap_concentrated:集中在权重股|"
        "扩散到等权=broadening_equal_weight:扩散到等权|无明显集中=balanced:无明显集中|"
        "数据不足=unknown:数据不足"
    ),
    "market_trend": (
        "上升=uptrend:上升|下降=downtrend:下降|震荡=sideways:震荡|"
        "历史不足=insufficient_history:历史不足|—=not_applicable:—"
    ),
    "rrg_quadrant": "领先=leading:领先|转弱=weakening:转弱|落后=lagging:落后|改善=improving:改善",
    "positioning_crowd": "多头拥挤=crowded_long:多头拥挤|空头拥挤=crowded_short:空头拥挤",
    "funding_state": "ample:充裕|tightening:边际收紧|stressed:承压|unknown:数据不足",
    "iv_curve_regime": "contango:正向升水|flat:平坦|backwardation:倒挂|unknown:数据不足",
    "event_prompt_status": "triggered:已触发|not_triggered:未触发|data_incomplete:数据未齐",
    "breadth_gate_status": "passed:达标|blocked:阻断",
    "ratio_group": "divergence:大小盘与等权背离|offense_defense:进攻/防守比",
    "plumbing_percentile_status": "ok:有效|insufficient_history:历史样本不足|not_applicable:不适用",
    "plumbing_freshness_status": "ok:新鲜|stale:滞后|missing:缺失",
    "leverage_sign_state": (
        "tight_stress:杠杆紧绷|loose_expansion:杠杆宽松|neutral:中性|unknown:数据不足"
    ),
    "stretch_null_reason": (
        "insufficient_obs:有效观测不足|stale:数据滞后|invalid_price:价格异常|"
        "incomplete_basket_membership:篮子成分未全员上市"
    ),
    "holdings_coverage_status": "partial_top_holdings:部分前N大成分|full_holdings:完整成分",
    "business_model": (
        "growth:成熟盈利成长|cycle:强周期|saas_capex:高增软件/高CapEx|new:新股/前瞻成长"
    ),
    "earnings_status": "clear:安全|blackout:黑窗|unknown:未知",
    "revision_direction": "上修=up:上修|持平=flat:持平|下修=down:下修",
    "margin_trend": "改善=improving:改善|稳定=stable:稳定|承压=pressured:承压",
    "price_band_metric": (
        "pe:PE (TTM 总额口径)|pb:PB (市净率)|ps:PS (市销率)|ev_sales:EV / Sales|"
        "normalized_pe:常态化盈利 PE（5Y 中位净利率）"
    ),
    "price_band_zone": (
        "below_p20:低于自身 5Y P20|p20_to_p50:自身 5Y P20–P50 区间|"
        "p50_to_p80:自身 5Y P50–P80 区间|above_p80:高于自身 5Y P80"
    ),
    "calc_method": (
        "forward_pe:远期市盈率|ev_sales:EV/营收|ev_ebitda:EV/EBITDA|pb:市净率|faded_dcf:衰减DCF"
    ),
    "scenario_case": "bear:悲观|base:基准|bull:乐观",
    "dossier_status": "active:生效|superseded:已替代|archived:已归档",
    "dossier_freshness_state": "fresh:新鲜|review_due:待复核|stale:过期",
    "dossier_trigger_effect": "rerate_up:上修|rerate_down:下修|invalidate:失效",
    "dossier_trigger_state": "fired:已触发|armed:待命|unknown:未知|review_due:待复核|manual:人工",
    "dossier_peer_role": "direct:直接对标|adjacent:相邻赛道|aspirational:标杆参照",
    "dossier_peer_metric_source": "live:实时库内|authored:研究引用|missing:缺失",
    "dossier_evidence_kind": (
        "filing:监管披露|transcript:业绩会纪要|dataset:数据集|article:研究文章|model:测算模型"
    ),
    "dossier_capital_structure": "live:实时资本结构|pinned:锁定资本结构",
    "dossier_catalyst_skew": "up:偏上行|down:偏下行|binary:双向事件",
    "legacy_source_status": "ready:可读|unreadable:不可读|missing:缺失",
    "warm_overall_status": "ok:全部预热成功|degraded:部分预热失败",
    "warm_screen_status": "ok:成功|failed:失败",
    "sector_scope": (
        "all:全市场|strong_xl:仅强行业|strong_themes:仅强主题|strong_any:强行业或强主题"
    ),
    "momentum_trend_state": "多头=uptrend:多头|震荡=consolidation:震荡|破位=broken:破位",
    "weekly_status": "new_entrant:本周新进|sustained_leader:持续领涨",
    "drop_reason": (
        "excluded_by_v4_filter:未过基础过滤|"
        "excluded_by_sector_or_subindustry:板块/子行业排除|"
        "excluded_by_missing_data:数据缺失剔除|excluded_by_market_cap:市值低于门槛|"
        "excluded_by_vol_or_gap:波动/跳空/ATR超限|excluded_by_fundamental:SEC基本面未达标|"
        "excluded_by_sector_cap:单板块席位上限|rank_below_top:排名跌出前N|"
        "not_scored:未入围评分池"
    ),
    "event_control_mode": "non_triggered:非触发日全样本|condition_subset:条件子集对照",
    "event_gate_metric": "return:收益中位数|drawdown:回撤中位数",
    "event_gate_direction": "better:优于对照|worse:差于对照",
    "event_gate_status": "passed:通过|failed:未通过",
    "contract_stability": "stable:稳定契约|experimental:实验契约",
    "theme_cluster": (
        "ai_infra:AI底座|software_frontier:软件前沿|consumer_defense:消费防御|cyclical_bio:周期国防"
    ),
    "sector_weighting_mode": "etf:直连 ETF|capped_cw:截尾市值加权|equal_weight_fallback:等权回退",
    "pullback_phase": "none:未激活|drawdown:下跌期|rebound:反弹期",
    "tier_benchmark_status": "ok:覆盖达标|insufficient_universe:覆盖不足",
    "strategy_return_basis": (
        "total_return:全收益（含分红）|price_return_only:仅价格收益（不含分红）"
    ),
    "strategy_price_basis": "split_adj_div_unadj:拆股复权原始交易价（不含分红）",
    "strategy_leg_state": (
        "active_full:满额持仓|active_reduced:降档持仓|flat_signal_off:信号空仓|"
        "flat_filtered_out:选股过滤空仓|flat_stopped_atr:ATR 追踪止损空仓|"
        "flat_stopped_dd:组合回撤止损空仓"
    ),
    "strategy_reason_code": (
        "regime_signal_on:状态信号开启|regime_signal_off:状态信号关闭|"
        "regime_ladder_step:状态阶梯降档|hysteresis_persist_hold:确认期防抖保持|"
        "hysteresis_min_hold:最短持有期锁定|selection_passed:单腿准入通过|"
        "selection_filtered:单腿过滤剔除|selection_top_k_excluded:相对强度排名未入选|"
        "selection_buffer_retained:排名缓冲区保留持仓|sizing_clipped:单标的权重上限截断|"
        "atr_trail_stopped:触发单腿 ATR 追踪止损|atr_trail_cooldown:单腿 ATR 止损冷却中|"
        "fixed_dd_stopped:触发组合 Stage A 回撤止损|fixed_dd_cooldown:组合回撤止损冷却中|"
        "event_ref_active:上游事件窗生效|rebalance_cadence_hold:非再平衡日维持目标权重|"
        "rebalance_band_hold:权重变动低于再平衡阈值维持"
    ),
    "strategy_missing_reason": (
        "missing_symbol_bars:缺少标的日线行情|missing_benchmark_bars:缺少基准日线行情|"
        "non_aligned_symbol_dates:多标的交易日历不对齐|"
        "insufficient_warmup:历史交易日不足原语预热窗口|"
        "missing_dividend_coverage:缺少覆盖全区间的分红核验|"
        "unmatched_dividend_ex_date:存在无对应日线的除息日|"
        "missing_real_open:缺少真实开盘价（平棒）|"
        "atr_requires_real_range:ATR 需要真实日内振幅|"
        "missing_us3m_fixing:缺少或过期的 US3M 定盘利率|"
        "missing_event_timeline:缺少上游事件时间线|"
        "missing_event_metadata:缺少上游事件正交元数据|missing_macro_series:缺少宏观序列数据|"
        "collinear_event_in_vote:投票组合中存在共线事件|"
        "missing_signal_value:评估窗口内存在缺失信号值|"
        "no_overlapping_sessions:标的之间无重叠交易日|"
        "invalid_bar_data:行情或分红数据非法（非正/无序）|"
        "accounting_error:收益核算或定容数值异常"
    ),
    "strategy_verdict": (
        "descriptive:描述性试算|pass_dev:Dev 通过|fail_dev:Dev 未通过|fail_fdr:FDR 未通过|"
        "insufficient_oos:OOS 样本不足|fail_oos:OOS 未通过|promotable:可晋升|error:执行异常"
    ),
    "strategy_oos_status": (
        "oos_pass:OOS 非矛盾通过|oos_fail:OOS 未通过|insufficient_oos:OOS 样本不足|"
        "not_evaluated:尚未评估 OOS"
    ),
    "strategy_objective": (
        "risk_adjusted:风险调整主动夏普|drawdown:回撤控制 Martin Ratio|dip_buy:择时抄底年化超额"
    ),
    "strategy_data_tier": (
        "tradeable_etf:可交易 ETF|untradeable_index:不可交易指数|synthetic_tr:合成全收益背景"
    ),
    "freshness_group_state": "ok:正常|late:滞后",
    "freshness_item_state": "stale:滞后|quarantined:已隔离|missing:缺失",
    "ledger_verify_status": "ok:校验通过|corrupt:账本损坏",
    "cli_transport": "db:直连只读 SQLite|api:HTTP JSON API",
}
ENUM_REGISTRIES: dict[str, dict[str, tuple[str, str]]] = {
    name: _parse_registry(spec) for name, spec in _ENUM_TABLE.items()
}

# Additive experimental enum registries kept separate from `ENUM_REGISTRIES` so `tb schema list`
# (`tb.schema.v1.payload.json`) stays byte-for-byte locked at the original 73-command catalog.
_EXTENDED_ENUM_TABLE: dict[str, str] = {
    "rotation_bucket": "persistent_leader:持续领涨|improving_rotation:后排复苏跃迁",
    "rotation_subtype": (
        "persistent_leader:持续领涨|lagging_to_improving:落后转改善|improving_to_leading:改善切入领先"
    ),
    "rotation_exclude_reason": (
        "group_excluded:分组排除|coverage_unavailable:覆盖不可用|"
        "coverage_insufficient:覆盖不足|local_hype:局部情绪绑架|"
        "hype_share_high:情绪贡献过高|hype_unverified_basket:篮子情绪未核验|"
        "rrg_insufficient_history:RRG历史不足|not_in_rotation_bucket:非目标轮动桶|"
        "breadth_weak:内部广度不足"
    ),
    "pullback_anchor": "ema20:贴合EMA20|sma50:贴合SMA50|both:贴合EMA20与SMA50",
    "volume_contraction": "dry_up:缩量|elevated:放量|unavailable:数据不足",
    "flow_status": "inflow:净流入|neutral:中性|outflow_warning:流出警示",
    "stabilization_hint": (
        "reclaimed_ema20:收复EMA20|inside_day_tight:缩幅孕线|"
        "higher_low_touch:抬高底回踩|still_pulling_back:仍在回调"
    ),
    "candidate_exclude_reason": (
        "non_us_listed:非美股|insufficient_bars:日线不足|stale_bars:行情滞后|"
        "invalid_ohlc_or_atr:OHLC或ATR异常|"
        "low_liquidity:流动性不足|tier_unknown:分层未知|event_gap:事件跳空|"
        "trend_broken:趋势破位|deep_breakdown:深度破位|heavy_distribution:大单派发|"
        "pullback_outside_window:回调超出窗口|no_anchor_touch:未贴合均线锚点"
    ),
    "resilience_status": (
        "held_plus:强抗跌|held:抗跌|broke_after_trough:底后破位|normal:普通跟随|inactive:未激活"
    ),
    "constituent_tier": "leader:龙头|core_mid:中坚|speculative:高弹情绪|unknown:未知",
}
EXTENDED_ENUM_REGISTRIES: dict[str, dict[str, tuple[str, str]]] = {
    name: _parse_registry(spec) for name, spec in _EXTENDED_ENUM_TABLE.items()
}
ALL_ENUM_REGISTRIES: dict[str, dict[str, tuple[str, str]]] = {
    **ENUM_REGISTRIES,
    **EXTENDED_ENUM_REGISTRIES,
}


def coded(registry: str, value: str | None) -> dict[str, str] | None:
    """Map a scalar enum value to `{code, label}`, preserving `None` as `None`."""
    if value is None:
        return None
    else:
        pass
    mapping = ALL_ENUM_REGISTRIES.get(registry)
    if mapping is None:
        raise ValueError(f"未知枚举注册表：{registry!r}")
    else:
        pass
    pair = mapping.get(value)
    if pair is None:
        raise ValueError(f"枚举注册表 {registry!r} 中未映射的值：{value!r}")
    else:
        return {"code": pair[0], "label": pair[1]}


def enum_entries(registry: str) -> list[dict[str, str]]:
    """Return unique `{code, label}` entries in deterministic definition order."""
    mapping = ALL_ENUM_REGISTRIES.get(registry)
    if mapping is None:
        raise ValueError(f"未知枚举注册表：{registry!r}")
    else:
        pass
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for code, label in mapping.values():
        if code not in seen:
            seen.add(code)
            out.append({"code": code, "label": label})
        else:
            pass
    return out


def enum_codes(registry: str) -> list[str]:
    """Return unique ASCII snake_case codes for a registry."""
    return [item["code"] for item in enum_entries(registry)]


def _enrich_market(data: dict[str, Any]) -> dict[str, Any]:
    env = dict(data["environment"])
    env["conclusion_enum"] = coded("risk_conclusion", env["conclusion"])
    env["level_enum"] = coded("risk_state", env["level"])
    env["stance_enum"] = coded("market_stance", env["stance"])
    env["sentiment_enum"] = coded("market_sentiment", env["sentiment"])
    env["appetite_enum"] = coded("market_appetite", env["appetite"])
    env["concentration_enum"] = coded("market_concentration", env["concentration"])

    summary = dict(data["summary"])
    concl = dict(summary["conclusion"])
    concl["conclusion_enum"] = coded("risk_conclusion", concl["key"])
    concl["level_enum"] = coded("risk_state", concl["level"])
    summary["conclusion"] = concl
    summary["previous_conclusion_enum"] = coded("risk_conclusion", summary["previous_conclusion"])
    summary["channels"] = [
        {**ch, "state_enum": coded("risk_state", ch["state"])} for ch in summary["channels"]
    ]
    summary["changes"] = [
        {
            **chg,
            "before_enum": coded("risk_state", chg["before"]),
            "after_enum": coded("risk_state", chg["after"]),
        }
        for chg in summary["changes"]
    ]
    for ep_key in ("episode_stats_21", "episode_stats_63"):
        ep_val = summary.get(ep_key)
        if isinstance(ep_val, dict):
            summary[ep_key] = {
                **ep_val,
                "status_enum": coded("episode_stats_status", ep_val["status"]),
            }
        else:
            pass

    plumbing = dict(data["plumbing"])
    plumbing["funding_state_enum"] = coded("funding_state", plumbing["funding_state"])

    event_prompts = [
        {**p, "status_enum": coded("event_prompt_status", p["status"])}
        for p in data["event_prompts"]
    ]

    groups = []
    for grp in data["groups"]:
        cards = []
        for card in grp["cards"]:
            trend_obj = dict(card["trend"])
            trend_obj["trend_enum"] = coded("market_trend", trend_obj["label"])
            cards.append(
                {
                    **card,
                    "state_enum": coded("risk_state", card["state"]),
                    "trend": trend_obj,
                }
            )
        groups.append({**grp, "cards": cards})

    positioning = dict(data["positioning"])
    positioning["rows"] = [
        {**row, "crowd_enum": coded("positioning_crowd", row["crowd"])}
        for row in positioning["rows"]
    ]

    return {
        **data,
        "environment": env,
        "summary": summary,
        "plumbing": plumbing,
        "event_prompts": event_prompts,
        "groups": groups,
        "positioning": positioning,
    }


def _enrich_breadth(data: dict[str, Any]) -> dict[str, Any]:
    internal = dict(data["internal"])
    cov = dict(internal["coverage"])
    gate_key = "passed" if cov["gate_passed"] else "blocked"
    cov["gate_status_enum"] = coded("breadth_gate_status", gate_key)
    internal["coverage"] = cov
    return {
        **data,
        "internal": internal,
        "divergence_ratios": [
            {**r, "group_enum": coded("ratio_group", r["group"])} for r in data["divergence_ratios"]
        ],
        "offense_defense": [
            {**r, "group_enum": coded("ratio_group", r["group"])} for r in data["offense_defense"]
        ],
    }


def _enrich_volatility(data: dict[str, Any]) -> dict[str, Any]:
    iv_curve = {
        **data["iv_curve"],
        "regime_enum": coded("iv_curve_regime", data["iv_curve"]["regime"]),
    }
    fcl = dict(data["funding_credit_leverage"])
    fcl_summary = {
        **fcl["summary"],
        "funding_state_enum": coded("funding_state", fcl["summary"]["funding_state"]),
    }
    fcl["summary"] = fcl_summary
    fcl["series"] = [
        {
            **s,
            "percentile_status_enum": coded("plumbing_percentile_status", s["percentile_status"]),
            "freshness_status_enum": coded("plumbing_freshness_status", s["freshness_status"]),
        }
        for s in fcl["series"]
    ]
    fcl["leverage_legend"] = {
        **fcl["leverage_legend"],
        "sign_state_enum": coded("leverage_sign_state", fcl["leverage_legend"]["sign_state"]),
    }
    return {
        **data,
        "iv_curve": iv_curve,
        "funding_credit_leverage": fcl,
    }


def _enrich_sectors(data: dict[str, Any]) -> dict[str, Any]:
    groups = []
    for grp in data["groups"]:
        rows = []
        for row in grp["rows"]:
            stretch = row.get("stretch")
            if isinstance(stretch, dict):
                enriched_stretch: dict[str, Any] | None = {
                    **stretch,
                    "rank_null_reason_enum": coded(
                        "stretch_null_reason", stretch.get("rank_null_reason")
                    ),
                }
            else:
                enriched_stretch = stretch
            rows.append(
                {
                    **row,
                    "trend_enum": coded("market_trend", row["trend"]),
                    "quadrant_enum": coded("rrg_quadrant", row["quadrant"]),
                    "cluster_enum": coded("theme_cluster", row.get("cluster")),
                    "weighting_mode_enum": coded(
                        "sector_weighting_mode", row.get("weighting_mode")
                    ),
                    "stretch": enriched_stretch,
                }
            )
        groups.append({**grp, "rows": rows})
    trails = [
        {**trail, "quadrant_enum": coded("rrg_quadrant", trail["quadrant"])}
        for trail in data["trails"]
    ]
    pw = data.get("pullback_window")
    if isinstance(pw, dict):
        enriched_pw: dict[str, Any] | None = {
            **pw,
            "phase_enum": coded("pullback_phase", pw.get("phase")),
        }
    else:
        enriched_pw = pw
    return {
        **data,
        "tier_benchmark_status_enum": coded(
            "tier_benchmark_status", data.get("tier_benchmark_status")
        ),
        "pullback_window": enriched_pw,
        "groups": groups,
        "trails": trails,
    }


def _enrich_holdings(data: dict[str, Any]) -> dict[str, Any]:
    etfs = [
        {
            **item,
            "coverage_status_enum": coded(
                "holdings_coverage_status",
                "partial_top_holdings" if item["is_top_holdings_snapshot"] else "full_holdings",
            ),
        }
        for item in data["etfs"]
    ]
    return {**data, "etfs": etfs}


def _enrich_valuation_facts(data: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for row in data["rows"]:
        revs = dict(row["eps_revisions"])
        revs["rev_30d"] = {
            **revs["rev_30d"],
            "direction_enum": coded("revision_direction", revs["rev_30d"]["direction"]),
        }
        revs["rev_90d"] = {
            **revs["rev_90d"],
            "direction_enum": coded("revision_direction", revs["rev_90d"]["direction"]),
        }
        q4 = {
            **row["quality_4q"],
            "gross_margin_trend_enum": coded(
                "margin_trend", row["quality_4q"]["gross_margin_trend"]
            ),
        }
        sec_ctx = dict(row["sector_context"])
        sec_ctx_enriched = {
            **sec_ctx,
            "rrg_quadrant_enum": coded("rrg_quadrant", sec_ctx["rrg_quadrant"]),
        }
        rows.append(
            {
                **row,
                "earnings_status_enum": coded("earnings_status", row["earnings_status"]),
                "eps_revisions": revs,
                "quality_4q": q4,
                "sector_context": sec_ctx_enriched,
            }
        )
    mc = dict(data["macro_context"])
    mc_enriched = {
        **mc,
        "risk_conclusion_enum": coded("risk_conclusion", mc["risk_conclusion_key"]),
        "risk_level_enum": coded("risk_state", mc["risk_level"]),
    }
    return {**data, "macro_context": mc_enriched, "rows": rows}


def _enrich_valuation_calc(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "method_enum": coded("calc_method", data["method"]),
        "scenarios": [
            {**s, "case_enum": coded("scenario_case", s["case"])} for s in data["scenarios"]
        ],
    }


def _enrich_dossier_body(dos: dict[str, Any], *, has_status: bool) -> dict[str, Any]:
    out = dict(dos)
    if has_status:
        out["status_enum"] = coded("dossier_status", out["status"])
    else:
        pass
    out["business_model_enum"] = coded("business_model", out["business_model"])
    runway = dict(out["runway"])
    runway["catalysts"] = [
        {**cat, "skew_enum": coded("dossier_catalyst_skew", cat["skew"])}
        for cat in runway["catalysts"]
    ]
    out["runway"] = runway
    peers = dict(out["peers"])
    peers["basis_enum"] = coded("calc_method", peers["basis"])
    peers["rows"] = [
        {**p, "role_enum": coded("dossier_peer_role", p["role"])} for p in peers["rows"]
    ]
    out["peers"] = peers
    val = dict(out["valuation"])
    val["method_enum"] = coded("calc_method", val["method"])
    val["capital_structure_enum"] = coded("dossier_capital_structure", val["capital_structure"])
    out["valuation"] = val
    out["triggers"] = [
        {**t, "effect_enum": coded("dossier_trigger_effect", t["effect"])} for t in out["triggers"]
    ]
    out["evidence"] = [
        {**e, "kind_enum": coded("dossier_evidence_kind", e["kind"])} for e in out["evidence"]
    ]
    return out


def _enrich_dossier_live(live: dict[str, Any]) -> dict[str, Any]:
    out = dict(live)
    out["freshness"] = {
        **out["freshness"],
        "state_enum": coded("dossier_freshness_state", out["freshness"]["state"]),
    }
    out["triggers"] = [
        {
            **t,
            "effect_enum": coded("dossier_trigger_effect", t["effect"]),
            "state_enum": coded("dossier_trigger_state", t["state"]),
        }
        for t in out["triggers"]
    ]
    peers = []
    for peer in out["peers"]:
        resolved = {
            k: {**cell, "source_enum": coded("dossier_peer_metric_source", cell["source"])}
            for k, cell in peer.get("resolved_metrics", {}).items()
        }
        peers.append(
            {
                **peer,
                "role_enum": coded("dossier_peer_role", peer["role"]),
                "resolved_metrics": resolved,
            }
        )
    out["peers"] = peers
    return out


def _enrich_dossier_list(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "items": [
            {
                **item,
                "status_enum": coded("dossier_status", item["status"]),
                "business_model_enum": coded("business_model", item["business_model"]),
                "method_enum": coded("calc_method", item["method"]),
                "freshness_state_enum": coded("dossier_freshness_state", item["freshness_state"]),
            }
            for item in data["items"]
        ],
    }


def _enrich_dossier_get(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "dossier": _enrich_dossier_body(data["dossier"], has_status=True),
        "live": _enrich_dossier_live(data["live"]),
    }


def _enrich_dossier_history(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "versions": [
            {
                **ver,
                "status_enum": coded("dossier_status", ver["status"]),
                "method_enum": coded("calc_method", ver["method"]),
            }
            for ver in data["versions"]
        ],
    }


def _enrich_dossier_validate(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "dossier": _enrich_dossier_body(data["dossier"], has_status=False),
        "live": _enrich_dossier_live(data["live"]),
    }


def _enrich_legacy_source(src: dict[str, Any]) -> dict[str, Any]:
    if not src["exists"]:
        status_code = "missing"
    elif src["readable"]:
        status_code = "ready"
    else:
        status_code = "unreadable"
    return {**src, "status_enum": coded("legacy_source_status", status_code)}


def _enrich_legacy_check(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "panel": _enrich_legacy_source(data["panel"]),
        "workstation": _enrich_legacy_source(data["workstation"]),
        "extra_sqlite_files": [_enrich_legacy_source(s) for s in data["extra_sqlite_files"]],
    }


def _enrich_warm(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "status_enum": coded("warm_overall_status", "ok" if data["ok"] else "degraded"),
        "screens": [
            {
                **screen,
                "status_enum": coded("warm_screen_status", "ok" if screen["ok"] else "failed"),
            }
            for screen in data["screens"]
        ],
    }


def _enrich_sector_tag(tag: dict[str, Any]) -> dict[str, Any]:
    return {
        **tag,
        "quadrant_enum": coded("rrg_quadrant", tag["quadrant"]),
        "trend_enum": coded("market_trend", tag["trend"]),
    }


def _enrich_momentum_candidate(cand: dict[str, Any]) -> dict[str, Any]:
    brief = cand.get("valuation_brief")
    if isinstance(brief, dict):
        enriched_brief: dict[str, Any] | None = {
            **brief,
            "business_model_enum": coded("business_model", brief["business_model"]),
        }
    else:
        enriched_brief = brief
    return {
        **cand,
        "trend_state_enum": coded("momentum_trend_state", cand["trend_state"]),
        "earnings_status_enum": coded("earnings_status", cand["earnings_status"]),
        "weekly_status_enum": coded("weekly_status", cand.get("weekly_status")),
        "valuation_brief": enriched_brief,
    }


def _enrich_momentum_scan(data: dict[str, Any]) -> dict[str, Any]:
    wd = dict(data["weekly_delta"])
    wd["dropped_from_top"] = [
        {**item, "drop_reason_enum": coded("drop_reason", item["drop_reason"])}
        for item in wd["dropped_from_top"]
    ]
    return {
        **data,
        "sector_scope_enum": coded("sector_scope", data["sector_scope"]),
        "strong_xl": [_enrich_sector_tag(t) for t in data["strong_xl"]],
        "strong_themes": [_enrich_sector_tag(t) for t in data["strong_themes"]],
        "sector_options": [_enrich_sector_tag(t) for t in data["sector_options"]],
        "featured_picks": [_enrich_momentum_candidate(c) for c in data["featured_picks"]],
        "candidates": [_enrich_momentum_candidate(c) for c in data["candidates"]],
        "weekly_delta": wd,
    }


def _enrich_event_backtest(data: dict[str, Any]) -> dict[str, Any]:
    rep = dict(data["report"])
    rep["control_mode_enum"] = coded("event_control_mode", rep["control_mode"])
    gate = dict(rep["gate"])
    gate["metric_enum"] = coded("event_gate_metric", gate["metric"])
    gate["direction_enum"] = coded("event_gate_direction", gate["direction"])
    gate["status_enum"] = coded("event_gate_status", "passed" if gate["passed"] else "failed")
    rep["gate"] = gate

    live = {
        **data["live"],
        "status_enum": coded("event_prompt_status", data["live"]["status"]),
    }
    return {**data, "report": rep, "live": live}


def _enrich_strategy_backtest(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "objective_detail_enum": coded("strategy_objective", data["objective_enum"]),
        "data_tier_enum": coded("strategy_data_tier", data["data_tier"]),
        "verdict_enum": coded("strategy_verdict", data["verdict"]),
    }


def _enrich_strategy_signal(data: dict[str, Any]) -> dict[str, Any]:
    # Preserve `target_exposure/1` byte-for-byte identical to HTTP `/signal`.
    return dict(data)


def _enrich_data_status(data: dict[str, Any]) -> dict[str, Any]:
    freshness = dict(data["freshness"])
    freshness["groups"] = [
        {**g, "state_enum": coded("freshness_group_state", g["state"])} for g in freshness["groups"]
    ]
    freshness["stale"] = [
        {**it, "state_enum": coded("freshness_item_state", it["state"])}
        for it in freshness["stale"]
    ]
    return {
        **data,
        "transport_enum": coded("cli_transport", data["transport"]),
        "freshness": freshness,
    }


def _enrich_data_stale(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "transport_enum": coded("cli_transport", data["transport"]),
        "items": [
            {**it, "state_enum": coded("freshness_item_state", it["state"])} for it in data["items"]
        ],
    }


def _enrich_ledger_verify(data: dict[str, Any]) -> dict[str, Any]:
    ev = {
        **data["event_trials"],
        "status_enum": coded("ledger_verify_status", data["event_trials"]["status"]),
    }
    st = {
        **data["strategy_trials"],
        "status_enum": coded("ledger_verify_status", data["strategy_trials"]["status"]),
    }
    return {
        **data,
        "transport_enum": coded("cli_transport", data["transport"]),
        "status_enum": coded("ledger_verify_status", data["status"]),
        "event_trials": ev,
        "strategy_trials": st,
    }


def _enrich_passthrough(data: dict[str, Any]) -> dict[str, Any]:
    return dict(data)


def _enrich_schema_list(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "commands": [
            {**item, "stability_enum": coded("contract_stability", item["stability"])}
            for item in data["commands"]
        ],
    }


def _enrich_rotation_pullbacks(data: dict[str, Any]) -> dict[str, Any]:
    def _enrich_cand(item: dict[str, Any]) -> dict[str, Any]:
        return {
            **item,
            "tier_enum": coded("constituent_tier", item.get("tier")),
            "pullback_anchor_enum": coded("pullback_anchor", item.get("pullback_anchor")),
            "volume_contraction_enum": coded("volume_contraction", item.get("volume_contraction")),
            "flow_status_enum": coded("flow_status", item.get("flow_status")),
            "stabilization_hint_enum": coded("stabilization_hint", item.get("stabilization_hint")),
            "resilience_status_enum": coded("resilience_status", item.get("resilience_status")),
        }

    return {
        **data,
        "target_sectors": [
            {
                **item,
                "rotation_bucket_enum": coded("rotation_bucket", item.get("rotation_bucket")),
                "rotation_subtype_enum": coded("rotation_subtype", item.get("rotation_subtype")),
                "quadrant_enum": coded("rrg_quadrant", item.get("quadrant")),
            }
            for item in data.get("target_sectors", [])
        ],
        "excluded_sectors": [
            {
                **item,
                "exclude_reason_enum": coded("rotation_exclude_reason", item.get("exclude_reason")),
                "quadrant_enum": coded("rrg_quadrant", item.get("quadrant")),
            }
            for item in data.get("excluded_sectors", [])
        ],
        "candidates": [_enrich_cand(c) for c in data.get("candidates", [])],
        "overextended_leaders": [_enrich_cand(c) for c in data.get("overextended_leaders", [])],
        "speculative_watchlist": [_enrich_cand(c) for c in data.get("speculative_watchlist", [])],
        "excluded_candidates": [
            {
                **item,
                "tier_enum": coded("constituent_tier", item.get("tier")),
                "exclude_reason_enum": coded(
                    "candidate_exclude_reason", item.get("exclude_reason")
                ),
            }
            for item in data.get("excluded_candidates", [])
        ],
    }


_EXPLICIT_ENRICHERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "snapshot market": _enrich_market,
    "snapshot breadth": _enrich_breadth,
    "snapshot volatility": _enrich_volatility,
    "snapshot sectors": _enrich_sectors,
    "snapshot holdings": _enrich_holdings,
    "snapshot rotation-pullbacks": _enrich_rotation_pullbacks,
    "valuation facts": _enrich_valuation_facts,
    "valuation calc": _enrich_valuation_calc,
    "valuation dossier list": _enrich_dossier_list,
    "valuation dossier get": _enrich_dossier_get,
    "valuation dossier history": _enrich_dossier_history,
    "valuation dossier validate": _enrich_dossier_validate,
    "legacy check": _enrich_legacy_check,
    "warm": _enrich_warm,
    "momentum scan": _enrich_momentum_scan,
    "event-backtest": _enrich_event_backtest,
    "strategy backtest": _enrich_strategy_backtest,
    "strategy signal": _enrich_strategy_signal,
    "data status": _enrich_data_status,
    "data stale": _enrich_data_stale,
    "ledger verify": _enrich_ledger_verify,
    "schema": _enrich_schema_list,
}

_ENRICHERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    c.command: _EXPLICIT_ENRICHERS.get(c.command, _enrich_passthrough)
    for c in (*COMMAND_LIST, *EXTENDED_COMMAND_LIST)
}


def enrich_payload(command: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `data` enriched with dual `{code, label}` enum fields."""
    if command not in _ENRICHERS:
        raise ValueError(f"未注册的 CLI 枚举增强器：{command!r}")
    else:
        return _ENRICHERS[command](data)
