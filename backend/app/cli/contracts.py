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


COMMAND_LIST: tuple[CommandContract, ...] = (
    CommandContract(
        command="snapshot market",
        schema_version="tb.market/1",
        stability="stable",
        aliases=("market", "snapshot market"),
        summary="客观市场状态、风险三渠道、管道摘要、读数、XL 板块与期货持仓快照",
        fixture_name="tb.market.v1.schema.json",
    ),
    CommandContract(
        command="snapshot breadth",
        schema_version="tb.breadth/1",
        stability="stable",
        aliases=("breadth", "snapshot breadth"),
        summary="SP500 内部市场广度（>=95% 门禁）、核心宽基与大小盘/攻防结构比值",
        fixture_name="tb.breadth.v1.schema.json",
    ),
    CommandContract(
        command="snapshot volatility",
        schema_version="tb.volatility/1",
        stability="stable",
        aliases=("volatility", "snapshot volatility"),
        summary="CBOE 期权 IV 曲线与分位、信用流动性、资金管道与核心 ETF 大单代理",
        fixture_name="tb.volatility.v1.schema.json",
    ),
    CommandContract(
        command="snapshot sectors",
        schema_version="tb.sectors/1",
        stability="stable",
        aliases=("sectors", "snapshot sectors"),
        summary="标准 11 板块、17 核心赛道与 7 风格相对强弱、RRG 象限轨迹与伸展分位",
        fixture_name="tb.sectors.v1.schema.json",
    ),
    CommandContract(
        command="snapshot holdings",
        schema_version="tb.holdings/1",
        stability="stable",
        aliases=("holdings", "snapshot holdings"),
        summary="公开 ETF 成分权重只读快照导出（不含任何个人持仓权重）",
        fixture_name="tb.holdings.v1.schema.json",
    ),
    CommandContract(
        command="valuation facts",
        schema_version="tb.valuation.facts/1",
        stability="stable",
        aliases=("valuation facts", "facts"),
        summary="无状态观察池估值事实、4 类商业模式倍数分位、财务质检与 EPS 修正",
        fixture_name="tb.valuation.facts.v1.schema.json",
    ),
    CommandContract(
        command="valuation calc",
        schema_version="tb.valuation.calc/1",
        stability="stable",
        aliases=("valuation calc", "calc"),
        summary="纯函数无状态估值三情景与敏感性矩阵反算",
        fixture_name="tb.valuation.calc.v1.schema.json",
    ),
    CommandContract(
        command="valuation dossier list",
        schema_version="tb.valuation.dossier.list/1",
        stability="stable",
        aliases=("valuation dossier list", "dossier list"),
        summary="已发布估值研究档案列表与实时空间/触发状态",
        fixture_name="tb.valuation.dossier.list.v1.schema.json",
    ),
    CommandContract(
        command="valuation dossier get",
        schema_version="tb.valuation.dossier.get/1",
        stability="stable",
        aliases=("valuation dossier get", "dossier get"),
        summary="指定个股估值研究档案全文与实时重算视图",
        fixture_name="tb.valuation.dossier.get.v1.schema.json",
    ),
    CommandContract(
        command="valuation dossier history",
        schema_version="tb.valuation.dossier.history/1",
        stability="stable",
        aliases=("valuation dossier history", "dossier history"),
        summary="指定个股估值研究档案历史版本索引",
        fixture_name="tb.valuation.dossier.history.v1.schema.json",
    ),
    CommandContract(
        command="valuation dossier validate",
        schema_version="tb.valuation.dossier.validate/1",
        stability="stable",
        aliases=("valuation dossier validate", "dossier validate"),
        summary="无状态校验并试算本地 dossier/1 JSON 文件",
        fixture_name="tb.valuation.dossier.validate.v1.schema.json",
    ),
    CommandContract(
        command="legacy check",
        schema_version="tb.legacy.check/1",
        stability="stable",
        aliases=("legacy check", "legacy"),
        summary="严格只读（mode=ro）核查本地可选历史数据源覆盖率与重叠一致性",
        fixture_name="tb.legacy.check.v1.schema.json",
    ),
    CommandContract(
        command="warm",
        schema_version="tb.warm/1",
        stability="stable",
        aliases=("warm",),
        summary="通过本机回环 HTTP 串行预热全站页面与状态缓存",
        fixture_name="tb.warm.v1.schema.json",
    ),
    CommandContract(
        command="momentum scan",
        schema_version="tb.momentum.scan/1",
        stability="experimental",
        aliases=("momentum", "momentum scan"),
        summary="v4/v5 质量动量榜、机构卫生过滤与周度增量发现（实验契约）",
        fixture_name=None,
    ),
    CommandContract(
        command="event-backtest",
        schema_version="tb.event_backtest/1",
        stability="experimental",
        aliases=("event-backtest", "events"),
        summary="声明式点时事件流前瞻回测与实时判定（实验契约）",
        fixture_name=None,
    ),
    CommandContract(
        command="strategy backtest",
        schema_version="tb.strategy.backtest/1",
        stability="experimental",
        aliases=("strategy backtest", "strategy-backtest"),
        summary="声明式策略 Dev 描述性回测（严格只读、物理截断于 OOS 封存日之前，实验契约）",
        fixture_name=None,
    ),
    CommandContract(
        command="strategy signal",
        schema_version="tb.strategy.signal/1",
        stability="experimental",
        aliases=("strategy signal", "strategy-signal"),
        summary=(
            "读取策略目标暴露信号 target_exposure/1"
            "（严格只读，data 与 HTTP /signal 规范 JSON 逐字节等价，实验契约）"
        ),
        fixture_name=None,
    ),
    CommandContract(
        command="data status",
        schema_version="tb.data.status/1",
        stability="experimental",
        aliases=("data status", "status"),
        summary=(
            "查询数据库 generation、as_of 与数据集分组新鲜度摘要（双通道 --db / --api，v4 控制面）"
        ),
        fixture_name=None,
        envelope_version=ENVELOPE_VERSION_V1_1,
    ),
    CommandContract(
        command="data stale",
        schema_version="tb.data.stale/1",
        stability="experimental",
        aliases=("data stale", "stale"),
        summary="查询全部滞后、隔离或缺失数据集明细（支持 --group 过滤与双通道 --db / --api）",
        fixture_name=None,
        envelope_version=ENVELOPE_VERSION_V1_1,
    ),
    CommandContract(
        command="ledger verify",
        schema_version="tb.ledger.verify/1",
        stability="experimental",
        aliases=("ledger verify", "ledger"),
        summary=(
            "校验 event_trials 与 strategy_trials 四触发器哈希链及分红覆盖完整性（异常退出码 21）"
        ),
        fixture_name=None,
        envelope_version=ENVELOPE_VERSION_V1_1,
    ),
    CommandContract(
        command="schema",
        schema_version="tb.schema/1",
        stability="stable",
        aliases=("schema", "schema list"),
        summary="离线查询全部 tb CLI 命令契约目录、版本与稳定性级别",
        fixture_name="tb.schema.v1.schema.json",
    ),
)

COMMANDS: dict[str, CommandContract] = {c.command: c for c in COMMAND_LIST}


def _build_alias_index() -> dict[str, CommandContract]:
    index: dict[str, CommandContract] = {}
    for contract in COMMAND_LIST:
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
    if command not in COMMANDS:
        raise ValueError(f"未注册的 CLI 命令契约：{command!r}")
    else:
        return COMMANDS[command]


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


# Canonical enum registries: registry_name -> {raw_value: (ascii_snake_case_code, display_label)}.
ENUM_REGISTRIES: dict[str, dict[str, tuple[str, str]]] = {
    "risk_state": {
        "normal": ("normal", "正常"),
        "alert": ("alert", "警戒"),
        "high": ("high", "高"),
        "unknown": ("unknown", "数据不足"),
    },
    "risk_conclusion": {
        "calm": ("calm", "顺势"),
        "顺势": ("calm", "顺势"),
        "vol_shock": ("vol_shock", "情绪性波动"),
        "情绪性波动": ("vol_shock", "情绪性波动"),
        "trend_weak": ("trend_weak", "趋势转弱"),
        "趋势转弱": ("trend_weak", "趋势转弱"),
        "correction": ("correction", "调整进行中"),
        "调整进行中": ("correction", "调整进行中"),
        "credit_stress": ("credit_stress", "信用压力"),
        "信用压力": ("credit_stress", "信用压力"),
        "risk_off": ("risk_off", "全面避险"),
        "全面避险": ("risk_off", "全面避险"),
        "unknown": ("unknown", "数据不足"),
        "数据不足": ("unknown", "数据不足"),
    },
    "market_stance": {
        "可以主动做": ("active", "可以主动做"),
        "保持保守": ("defensive", "保持保守"),
    },
    "episode_stats_status": {
        "insufficient_episodes": ("insufficient_episodes", "样本不足"),
        "not_significant": ("not_significant", "未达显著"),
        "notable": ("notable", "历史偏离显著"),
    },
    "market_sentiment": {
        "平稳": ("calm", "平稳"),
        "偏警戒": ("alert", "偏警戒"),
        "偏紧": ("tight", "偏紧"),
        "数据不足": ("unknown", "数据不足"),
    },
    "market_appetite": {
        "稳定": ("steady", "稳定"),
        "转弱": ("weakening", "转弱"),
        "下降": ("declining", "下降"),
        "数据不足": ("unknown", "数据不足"),
    },
    "market_concentration": {
        "集中在权重股": ("mega_cap_concentrated", "集中在权重股"),
        "扩散到等权": ("broadening_equal_weight", "扩散到等权"),
        "无明显集中": ("balanced", "无明显集中"),
        "数据不足": ("unknown", "数据不足"),
    },
    "market_trend": {
        "上升": ("uptrend", "上升"),
        "下降": ("downtrend", "下降"),
        "震荡": ("sideways", "震荡"),
        "历史不足": ("insufficient_history", "历史不足"),
        "—": ("not_applicable", "—"),
    },
    "rrg_quadrant": {
        "领先": ("leading", "领先"),
        "转弱": ("weakening", "转弱"),
        "落后": ("lagging", "落后"),
        "改善": ("improving", "改善"),
    },
    "positioning_crowd": {
        "多头拥挤": ("crowded_long", "多头拥挤"),
        "空头拥挤": ("crowded_short", "空头拥挤"),
    },
    "funding_state": {
        "ample": ("ample", "充裕"),
        "tightening": ("tightening", "边际收紧"),
        "stressed": ("stressed", "承压"),
        "unknown": ("unknown", "数据不足"),
    },
    "iv_curve_regime": {
        "contango": ("contango", "正向升水"),
        "flat": ("flat", "平坦"),
        "backwardation": ("backwardation", "倒挂"),
        "unknown": ("unknown", "数据不足"),
    },
    "event_prompt_status": {
        "triggered": ("triggered", "已触发"),
        "not_triggered": ("not_triggered", "未触发"),
        "data_incomplete": ("data_incomplete", "数据未齐"),
    },
    "breadth_gate_status": {
        "passed": ("passed", "达标"),
        "blocked": ("blocked", "阻断"),
    },
    "ratio_group": {
        "divergence": ("divergence", "大小盘与等权背离"),
        "offense_defense": ("offense_defense", "进攻/防守比"),
    },
    "plumbing_percentile_status": {
        "ok": ("ok", "有效"),
        "insufficient_history": ("insufficient_history", "历史样本不足"),
        "not_applicable": ("not_applicable", "不适用"),
    },
    "plumbing_freshness_status": {
        "ok": ("ok", "新鲜"),
        "stale": ("stale", "滞后"),
        "missing": ("missing", "缺失"),
    },
    "leverage_sign_state": {
        "tight_stress": ("tight_stress", "杠杆紧绷"),
        "loose_expansion": ("loose_expansion", "杠杆宽松"),
        "neutral": ("neutral", "中性"),
        "unknown": ("unknown", "数据不足"),
    },
    "stretch_null_reason": {
        "insufficient_obs": ("insufficient_obs", "有效观测不足"),
        "stale": ("stale", "数据滞后"),
        "invalid_price": ("invalid_price", "价格异常"),
        "incomplete_basket_membership": ("incomplete_basket_membership", "篮子成分未全员上市"),
    },
    "holdings_coverage_status": {
        "partial_top_holdings": ("partial_top_holdings", "部分前N大成分"),
        "full_holdings": ("full_holdings", "完整成分"),
    },
    "business_model": {
        "growth": ("growth", "成熟盈利成长"),
        "cycle": ("cycle", "强周期"),
        "saas_capex": ("saas_capex", "高增软件/高CapEx"),
        "new": ("new", "新股/前瞻成长"),
    },
    "earnings_status": {
        "clear": ("clear", "安全"),
        "blackout": ("blackout", "黑窗"),
        "unknown": ("unknown", "未知"),
    },
    "revision_direction": {
        "上修": ("up", "上修"),
        "持平": ("flat", "持平"),
        "下修": ("down", "下修"),
    },
    "margin_trend": {
        "改善": ("improving", "改善"),
        "稳定": ("stable", "稳定"),
        "承压": ("pressured", "承压"),
    },
    "price_band_metric": {
        "pe": ("pe", "PE (TTM 总额口径)"),
        "pb": ("pb", "PB (市净率)"),
        "ps": ("ps", "PS (市销率)"),
        "ev_sales": ("ev_sales", "EV / Sales"),
        "normalized_pe": ("normalized_pe", "常态化盈利 PE（5Y 中位净利率）"),
    },
    "price_band_zone": {
        "below_p20": ("below_p20", "低于自身 5Y P20"),
        "p20_to_p50": ("p20_to_p50", "自身 5Y P20–P50 区间"),
        "p50_to_p80": ("p50_to_p80", "自身 5Y P50–P80 区间"),
        "above_p80": ("above_p80", "高于自身 5Y P80"),
    },
    "calc_method": {
        "forward_pe": ("forward_pe", "远期市盈率"),
        "ev_sales": ("ev_sales", "EV/营收"),
        "ev_ebitda": ("ev_ebitda", "EV/EBITDA"),
        "pb": ("pb", "市净率"),
        "faded_dcf": ("faded_dcf", "衰减DCF"),
    },
    "scenario_case": {
        "bear": ("bear", "悲观"),
        "base": ("base", "基准"),
        "bull": ("bull", "乐观"),
    },
    "dossier_status": {
        "active": ("active", "生效"),
        "superseded": ("superseded", "已替代"),
        "archived": ("archived", "已归档"),
    },
    "dossier_freshness_state": {
        "fresh": ("fresh", "新鲜"),
        "review_due": ("review_due", "待复核"),
        "stale": ("stale", "过期"),
    },
    "dossier_trigger_effect": {
        "rerate_up": ("rerate_up", "上修"),
        "rerate_down": ("rerate_down", "下修"),
        "invalidate": ("invalidate", "失效"),
    },
    "dossier_trigger_state": {
        "fired": ("fired", "已触发"),
        "armed": ("armed", "待命"),
        "unknown": ("unknown", "未知"),
        "review_due": ("review_due", "待复核"),
        "manual": ("manual", "人工"),
    },
    "dossier_peer_role": {
        "direct": ("direct", "直接对标"),
        "adjacent": ("adjacent", "相邻赛道"),
        "aspirational": ("aspirational", "标杆参照"),
    },
    "dossier_peer_metric_source": {
        "live": ("live", "实时库内"),
        "authored": ("authored", "研究引用"),
        "missing": ("missing", "缺失"),
    },
    "dossier_evidence_kind": {
        "filing": ("filing", "监管披露"),
        "transcript": ("transcript", "业绩会纪要"),
        "dataset": ("dataset", "数据集"),
        "article": ("article", "研究文章"),
        "model": ("model", "测算模型"),
    },
    "dossier_capital_structure": {
        "live": ("live", "实时资本结构"),
        "pinned": ("pinned", "锁定资本结构"),
    },
    "dossier_catalyst_skew": {
        "up": ("up", "偏上行"),
        "down": ("down", "偏下行"),
        "binary": ("binary", "双向事件"),
    },
    "legacy_source_status": {
        "ready": ("ready", "可读"),
        "unreadable": ("unreadable", "不可读"),
        "missing": ("missing", "缺失"),
    },
    "warm_overall_status": {
        "ok": ("ok", "全部预热成功"),
        "degraded": ("degraded", "部分预热失败"),
    },
    "warm_screen_status": {
        "ok": ("ok", "成功"),
        "failed": ("failed", "失败"),
    },
    "sector_scope": {
        "all": ("all", "全市场"),
        "strong_xl": ("strong_xl", "仅强行业"),
        "strong_themes": ("strong_themes", "仅强主题"),
        "strong_any": ("strong_any", "强行业或强主题"),
    },
    "momentum_trend_state": {
        "多头": ("uptrend", "多头"),
        "震荡": ("consolidation", "震荡"),
        "破位": ("broken", "破位"),
    },
    "weekly_status": {
        "new_entrant": ("new_entrant", "本周新进"),
        "sustained_leader": ("sustained_leader", "持续领涨"),
    },
    "drop_reason": {
        "excluded_by_v4_filter": ("excluded_by_v4_filter", "未过基础过滤"),
        "excluded_by_sector_or_subindustry": (
            "excluded_by_sector_or_subindustry",
            "板块/子行业排除",
        ),
        "excluded_by_missing_data": ("excluded_by_missing_data", "数据缺失剔除"),
        "excluded_by_market_cap": ("excluded_by_market_cap", "市值低于门槛"),
        "excluded_by_vol_or_gap": ("excluded_by_vol_or_gap", "波动/跳空/ATR超限"),
        "excluded_by_fundamental": ("excluded_by_fundamental", "SEC基本面未达标"),
        "excluded_by_sector_cap": ("excluded_by_sector_cap", "单板块席位上限"),
        "rank_below_top": ("rank_below_top", "排名跌出前N"),
        "not_scored": ("not_scored", "未入围评分池"),
    },
    "event_control_mode": {
        "non_triggered": ("non_triggered", "非触发日全样本"),
        "condition_subset": ("condition_subset", "条件子集对照"),
    },
    "event_gate_metric": {
        "return": ("return", "收益中位数"),
        "drawdown": ("drawdown", "回撤中位数"),
    },
    "event_gate_direction": {
        "better": ("better", "优于对照"),
        "worse": ("worse", "差于对照"),
    },
    "event_gate_status": {
        "passed": ("passed", "通过"),
        "failed": ("failed", "未通过"),
    },
    "contract_stability": {
        "stable": ("stable", "稳定契约"),
        "experimental": ("experimental", "实验契约"),
    },
    "theme_cluster": {
        "ai_infra": ("ai_infra", "AI底座"),
        "software_frontier": ("software_frontier", "软件前沿"),
        "consumer_defense": ("consumer_defense", "消费防御"),
        "cyclical_bio": ("cyclical_bio", "周期国防"),
    },
    "sector_weighting_mode": {
        "etf": ("etf", "直连 ETF"),
        "capped_cw": ("capped_cw", "截尾市值加权"),
        "equal_weight_fallback": ("equal_weight_fallback", "等权回退"),
    },
    "pullback_phase": {
        "none": ("none", "未激活"),
        "drawdown": ("drawdown", "下跌期"),
        "rebound": ("rebound", "反弹期"),
    },
    "tier_benchmark_status": {
        "ok": ("ok", "覆盖达标"),
        "insufficient_universe": ("insufficient_universe", "覆盖不足"),
    },
    "strategy_return_basis": {
        "total_return": ("total_return", "全收益（含分红）"),
        "price_return_only": ("price_return_only", "仅价格收益（不含分红）"),
    },
    "strategy_price_basis": {
        "split_adj_div_unadj": ("split_adj_div_unadj", "拆股复权原始交易价（不含分红）"),
    },
    "strategy_leg_state": {
        "active_full": ("active_full", "满额持仓"),
        "active_reduced": ("active_reduced", "降档持仓"),
        "flat_signal_off": ("flat_signal_off", "信号空仓"),
        "flat_filtered_out": ("flat_filtered_out", "选股过滤空仓"),
        "flat_stopped_atr": ("flat_stopped_atr", "ATR 追踪止损空仓"),
        "flat_stopped_dd": ("flat_stopped_dd", "组合回撤止损空仓"),
    },
    "strategy_reason_code": {
        "regime_signal_on": ("regime_signal_on", "状态信号开启"),
        "regime_signal_off": ("regime_signal_off", "状态信号关闭"),
        "regime_ladder_step": ("regime_ladder_step", "状态阶梯降档"),
        "hysteresis_persist_hold": ("hysteresis_persist_hold", "确认期防抖保持"),
        "hysteresis_min_hold": ("hysteresis_min_hold", "最短持有期锁定"),
        "selection_passed": ("selection_passed", "单腿准入通过"),
        "selection_filtered": ("selection_filtered", "单腿过滤剔除"),
        "selection_top_k_excluded": ("selection_top_k_excluded", "相对强度排名未入选"),
        "sizing_clipped": ("sizing_clipped", "单标的权重上限截断"),
        "atr_trail_stopped": ("atr_trail_stopped", "触发单腿 ATR 追踪止损"),
        "atr_trail_cooldown": ("atr_trail_cooldown", "单腿 ATR 止损冷却中"),
        "fixed_dd_stopped": ("fixed_dd_stopped", "触发组合 Stage A 回撤止损"),
        "fixed_dd_cooldown": ("fixed_dd_cooldown", "组合回撤止损冷却中"),
        "event_ref_active": ("event_ref_active", "上游事件窗生效"),
    },
    "strategy_missing_reason": {
        "missing_symbol_bars": ("missing_symbol_bars", "缺少标的日线行情"),
        "missing_benchmark_bars": ("missing_benchmark_bars", "缺少基准日线行情"),
        "non_aligned_symbol_dates": ("non_aligned_symbol_dates", "多标的交易日历不对齐"),
        "insufficient_warmup": ("insufficient_warmup", "历史交易日不足原语预热窗口"),
        "missing_dividend_coverage": ("missing_dividend_coverage", "缺少覆盖全区间的分红核验"),
        "unmatched_dividend_ex_date": ("unmatched_dividend_ex_date", "存在无对应日线的除息日"),
        "missing_real_open": ("missing_real_open", "缺少真实开盘价（平棒）"),
        "atr_requires_real_range": ("atr_requires_real_range", "ATR 需要真实日内振幅"),
        "missing_us3m_fixing": ("missing_us3m_fixing", "缺少或过期的 US3M 定盘利率"),
        "missing_event_timeline": ("missing_event_timeline", "缺少上游事件时间线"),
        "missing_event_metadata": ("missing_event_metadata", "缺少上游事件正交元数据"),
        "collinear_event_in_vote": ("collinear_event_in_vote", "投票组合中存在共线事件"),
        "missing_signal_value": ("missing_signal_value", "评估窗口内存在缺失信号值"),
        "no_overlapping_sessions": ("no_overlapping_sessions", "标的之间无重叠交易日"),
        "invalid_bar_data": ("invalid_bar_data", "行情或分红数据非法（非正/无序）"),
        "accounting_error": ("accounting_error", "收益核算或定容数值异常"),
    },
    "strategy_verdict": {
        "descriptive": ("descriptive", "描述性试算"),
        "pass_dev": ("pass_dev", "Dev 通过"),
        "fail_dev": ("fail_dev", "Dev 未通过"),
        "fail_fdr": ("fail_fdr", "FDR 未通过"),
        "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
        "fail_oos": ("fail_oos", "OOS 未通过"),
        "promotable": ("promotable", "可晋升"),
        "error": ("error", "执行异常"),
    },
    "strategy_oos_status": {
        "oos_pass": ("oos_pass", "OOS 非矛盾通过"),
        "oos_fail": ("oos_fail", "OOS 未通过"),
        "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
        "not_evaluated": ("not_evaluated", "尚未评估 OOS"),
    },
    "strategy_objective": {
        "risk_adjusted": ("risk_adjusted", "风险调整主动夏普"),
        "drawdown": ("drawdown", "回撤控制 Martin Ratio"),
        "dip_buy": ("dip_buy", "择时抄底年化超额"),
    },
    "strategy_data_tier": {
        "tradeable_etf": ("tradeable_etf", "可交易 ETF"),
        "untradeable_index": ("untradeable_index", "不可交易指数"),
        "synthetic_tr": ("synthetic_tr", "合成全收益背景"),
    },
    "freshness_group_state": {
        "ok": ("ok", "正常"),
        "late": ("late", "滞后"),
    },
    "freshness_item_state": {
        "stale": ("stale", "滞后"),
        "quarantined": ("quarantined", "已隔离"),
        "missing": ("missing", "缺失"),
    },
    "ledger_verify_status": {
        "ok": ("ok", "校验通过"),
        "corrupt": ("corrupt", "账本损坏"),
    },
    "cli_transport": {
        "db": ("db", "直连只读 SQLite"),
        "api": ("api", "HTTP JSON API"),
    },
}


def coded(registry: str, value: str | None) -> dict[str, str] | None:
    """Map a scalar enum value to `{code, label}`, preserving `None` as `None`."""
    if value is None:
        return None
    else:
        pass
    mapping = ENUM_REGISTRIES.get(registry)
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
    mapping = ENUM_REGISTRIES.get(registry)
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
        pb_raw = dict(row["price_bands"])
        pb_enriched = {
            **pb_raw,
            "primary_metric_enum": coded("price_band_metric", pb_raw["primary_metric"]),
            "primary_position_zone_enum": coded("price_band_zone", pb_raw["primary_position_zone"]),
            "bands": [
                {
                    **band,
                    "metric_enum": coded("price_band_metric", band["metric"]),
                    "position_zone_enum": coded("price_band_zone", band["position_zone"]),
                }
                for band in pb_raw["bands"]
            ],
        }
        sec_ctx = dict(row["sector_context"])
        sec_ctx_enriched = {
            **sec_ctx,
            "rrg_quadrant_enum": coded("rrg_quadrant", sec_ctx["rrg_quadrant"]),
        }
        rows.append(
            {
                **row,
                "suggested_model_enum": coded("business_model", row["suggested_model"]),
                "active_model_enum": coded("business_model", row["active_model"]),
                "earnings_status_enum": coded("earnings_status", row["earnings_status"]),
                "eps_revisions": revs,
                "quality_4q": q4,
                "price_bands": pb_enriched,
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


def _enrich_schema_list(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **data,
        "commands": [
            {**item, "stability_enum": coded("contract_stability", item["stability"])}
            for item in data["commands"]
        ],
    }


_ENRICHERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "snapshot market": _enrich_market,
    "snapshot breadth": _enrich_breadth,
    "snapshot volatility": _enrich_volatility,
    "snapshot sectors": _enrich_sectors,
    "snapshot holdings": _enrich_holdings,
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


def enrich_payload(command: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `data` enriched with dual `{code, label}` enum fields."""
    if command not in _ENRICHERS:
        raise ValueError(f"未注册的 CLI 枚举增强器：{command!r}")
    else:
        return _ENRICHERS[command](data)
