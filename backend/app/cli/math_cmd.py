"""`tb math {metrics,factors,vol,cov,pca,stationarity,regime-matrix,cross-asset}` CLI commands.

Dual-transport (`--db` direct read-only SQLite vs `--api` HTTP JSON), zero I/O mutations,
and strict `tb.error/1` semantic exit-code mapping.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.cli.envelope import markdown_header, markdown_warnings, num, table, text
from app.cli.errors import data_or_sla_error, from_http_status, validation_error
from app.cli.transport import ApiClient, CliRuntime, read_spec_text
from app.data import store
from app.screens import quant_math_api as qapi

MathResult = tuple[str | None, dict[str, Any], list[str], int | None]


def _add_spec_arg(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--spec",
        default=None,
        help="可选 JSON 输入文件路径（或 '-' 从 stdin 读取；与命令行参数合并）",
    )


def add_math_subcommands(subparsers: argparse._SubParsersAction, add_common) -> None:
    sub_metrics = subparsers.add_parser(
        "metrics",
        help="计算 MinTRL、水下时长 TUW、VaR/ES 与波动率拖累",
        description="计算 MinTRL、水下时长 TUW、VaR/ES 与波动率拖累",
    )
    add_common(sub_metrics)
    _add_spec_arg(sub_metrics)
    sub_metrics.add_argument("--symbol", default=None, help="标的代码（如 SPY）")
    sub_metrics.add_argument("--strategy", type=int, default=None, help="策略 ID")
    sub_metrics.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_metrics.add_argument("--window", type=int, default=None, help="回溯交易日窗口")
    sub_metrics.add_argument("--sr-benchmark", type=float, default=0.0, help="年化基准夏普")
    sub_metrics.add_argument("--alpha", type=float, default=0.05, help="显著性水平（默认 0.05）")
    sub_metrics.add_argument("--no-hac", action="store_true", help="关闭 Lo HAC 自相关修正")
    sub_metrics.add_argument("--top-n", type=int, default=5, help="返回最深回撤区间数（默认 5）")

    sub_factors = subparsers.add_parser(
        "factors",
        help="计算 Newey-West HAC 多因子 OLS 归因",
        description="计算 Newey-West HAC 多因子 OLS 归因",
    )
    add_common(sub_factors)
    _add_spec_arg(sub_factors)
    sub_factors.add_argument("--symbol", default=None, help="标的代码")
    sub_factors.add_argument("--strategy", type=int, default=None, help="策略 ID")
    sub_factors.add_argument("--factors", default=None, help="逗号分隔因子代码，如 SPY,QQQ,TLT")
    sub_factors.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_factors.add_argument("--window", type=int, default=None, help="回溯交易日窗口")

    sub_vol = subparsers.add_parser(
        "vol",
        help="计算严格因果 EWMA、GARCH(1,1) 与波动率拖累",
        description="计算严格因果 EWMA、GARCH(1,1) 与波动率拖累",
    )
    add_common(sub_vol)
    _add_spec_arg(sub_vol)
    sub_vol.add_argument("--symbol", default=None, help="标的代码")
    sub_vol.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_vol.add_argument("--window", type=int, default=None, help="回溯交易日窗口")
    sub_vol.add_argument("--lam", type=float, default=0.94, help="EWMA 衰减系数（默认 0.94）")
    sub_vol.add_argument("--seed-window", type=int, default=20, help="EWMA 预热窗口（默认 20）")
    sub_vol.add_argument(
        "--dist", choices=("normal", "student_t"), default="normal", help="GARCH 残差分布"
    )
    sub_vol.add_argument("--causal-garch", action="store_true", help="附加滚动因果 GARCH(1,1) 序列")
    sub_vol.add_argument("--no-fit-mle", action="store_true", help="跳过 GARCH(1,1) MLE 拟合")
    sub_vol.add_argument("--tail-points", type=int, default=63, help="返回尾部点数（默认 63）")

    sub_cov = subparsers.add_parser(
        "cov",
        help="计算 Ledoit-Wolf 收缩协方差与相关矩阵",
        description="计算 Ledoit-Wolf 收缩协方差与相关矩阵",
    )
    add_common(sub_cov)
    _add_spec_arg(sub_cov)
    sub_cov.add_argument("--symbols", default=None, help="逗号分隔标的代码")
    sub_cov.add_argument(
        "--target",
        choices=("scaled_identity", "constant_corr"),
        default="scaled_identity",
        help="Ledoit-Wolf 收缩目标",
    )
    sub_cov.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_cov.add_argument("--window", type=int, default=252, help="窗口交易日数（默认 252）")

    sub_pca = subparsers.add_parser(
        "pca",
        help="计算跨资产 PCA、有效独立下注数 N_eff 与吸收率",
        description="计算跨资产 PCA、有效独立下注数 N_eff 与吸收率",
    )
    add_common(sub_pca)
    _add_spec_arg(sub_pca)
    sub_pca.add_argument("--symbols", default=None, help="逗号分隔标的代码")
    sub_pca.add_argument(
        "--target",
        choices=("scaled_identity", "constant_corr"),
        default="scaled_identity",
        help="Ledoit-Wolf 收缩目标",
    )
    sub_pca.add_argument("--no-lw", action="store_true", help="禁用 Ledoit-Wolf 收缩，改用样本阵")
    sub_pca.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_pca.add_argument("--window", type=int, default=252, help="窗口交易日数（默认 252）")

    sub_stat = subparsers.add_parser(
        "stationarity",
        help="计算 ADF 单位根检验、AR(1) 半衰期、Hurst 与 ACF",
        description="计算 ADF 单位根检验、AR(1) 半衰期、Hurst 与 ACF",
    )
    add_common(sub_stat)
    _add_spec_arg(sub_stat)
    sub_stat.add_argument("--symbol", default=None, help="标的代码")
    sub_stat.add_argument("--series-key", default=None, help="宏观序列键（如 HY_OAS）")
    sub_stat.add_argument("--use-returns", action="store_true", help="对日收益率而非收盘价检验")
    sub_stat.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_stat.add_argument("--window", type=int, default=None, help="回溯窗口长度")
    sub_stat.add_argument("--max-acf-lag", type=int, default=21, help="最大 ACF 阶数（默认 21）")
    sub_stat.add_argument("--adf-regression", choices=("c", "ct"), default="c", help="ADF 回归形式")
    sub_stat.add_argument(
        "--adf-autolag", choices=("AIC", "BIC"), default="AIC", help="ADF 滞后阶数准则"
    )

    sub_reg = subparsers.add_parser(
        "regime-matrix",
        help="计算严格因果四态波动率分层与跨资产稳健性矩阵",
        description="计算严格因果四态波动率分层与跨资产稳健性矩阵",
    )
    add_common(sub_reg)
    _add_spec_arg(sub_reg)
    sub_reg.add_argument("--strategy", type=int, default=None, help="策略 ID")
    sub_reg.add_argument("--event", type=int, default=None, help="事件 ID")
    sub_reg.add_argument(
        "--basis",
        choices=("vix_hybrid", "asset_rv_percentile", "asset_ewma_ratio"),
        default="vix_hybrid",
        help="因果波动率状态基线",
    )
    sub_reg.add_argument(
        "--split",
        choices=("dev_only", "full_unsealed"),
        default="dev_only",
        help="区间划分（未晋升策略/事件强制 dev_only）",
    )
    sub_reg.add_argument("--include-cross-asset", action="store_true", help="计算跨资产稳健矩阵")
    sub_reg.add_argument("--cross-asset-symbols", default=None, help="逗号分隔跨资产 ETF 列表")
    sub_reg.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_reg.add_argument(
        "--min-regime-sessions", type=int, default=63, help="单状态覆盖最小样本日（默认 63）"
    )

    sub_ca = subparsers.add_parser(
        "cross-asset",
        help="获取跨资产 PCA、Ledoit-Wolf 相关矩阵与因果波动率面板",
        description="获取跨资产 PCA、Ledoit-Wolf 相关矩阵与因果波动率面板",
    )
    add_common(sub_ca)
    sub_ca.add_argument("--window", type=int, default=252, help="回溯交易日窗口（默认 252）")
    sub_ca.add_argument("--as-of", default=None, help="截断日期 YYYY-MM-DD")
    sub_ca.add_argument("--symbols", default=None, help="可选逗号分隔 ETF 覆盖列表")


def _load_optional_json_spec(raw_spec: str | None) -> dict[str, Any]:
    if raw_spec is None:
        return {}
    else:
        pass
    text_body = read_spec_text(raw_spec, label="数学计算规格文件")
    try:
        parsed = json.loads(text_body)
    except json.JSONDecodeError as exc:
        raise validation_error(f"无法解析 JSON 规格：{exc}", code="invalid_json") from exc
    if not isinstance(parsed, dict):
        raise validation_error("JSON 规格顶层必须为对象", code="invalid_json")
    else:
        return parsed


def _split_csv(raw: str | None) -> list[str] | None:
    if raw is None or not raw.strip():
        return None
    else:
        return [s.strip().upper() for s in raw.split(",") if s.strip()]


def _translate_http_exc(exc: HTTPException) -> None:
    raise from_http_status(exc.status_code, str(exc.detail)) from exc


def _parse_model(model_cls, payload: dict[str, Any]):
    try:
        return model_cls.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise validation_error(f"参数校验失败（{loc}）：{first['msg']}") from exc


def _client_for(runtime: CliRuntime, api_client: ApiClient | None) -> ApiClient:
    if api_client is not None:
        return api_client
    else:
        return ApiClient(
            runtime.api_base_url(),
            write_token=runtime.resolve_write_token(),
            actor=runtime.actor.type,
            actor_id=runtime.actor.id,
        )


def run_math_command(
    kind: str,
    runtime: CliRuntime,
    args: argparse.Namespace,
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
    api_client: ApiClient | None = None,
) -> MathResult:
    """Execute any `tb math <kind>` command over `--db` or `--api`."""
    _ = now
    use_api = api_client is not None or runtime.use_api()
    if not use_api and conn is None:
        raise data_or_sla_error("内部状态异常：缺少只读数据库连接", code="missing_db_connection")
    else:
        pass

    gen: int | None = store.read_generation(conn) if conn is not None else None

    if kind == "cross-asset":
        if use_api:
            params: dict[str, Any] = {"window": args.window}
            if args.as_of:
                params["as_of"] = args.as_of
            else:
                pass
            if args.symbols:
                params["symbols"] = args.symbols
            else:
                pass
            raw = _client_for(runtime, api_client).get_json(
                "/api/math/cross-asset-profile", params=params
            )
            data = dict(raw)
        else:
            assert conn is not None
            try:
                resp = qapi.build_cross_asset_profile(
                    conn,
                    window=args.window,
                    as_of=args.as_of,
                    symbols=_split_csv(args.symbols),
                )
            except ValueError as exc:
                raise validation_error(str(exc)) from exc
            except HTTPException as exc:
                _translate_http_exc(exc)
            data = resp.model_dump()
        return data.get("as_of"), data, [], gen
    else:
        pass

    spec_dict = _load_optional_json_spec(getattr(args, "spec", None))

    if kind == "metrics":
        body = {
            **spec_dict,
            **({"symbol": args.symbol} if args.symbol else {}),
            **({"strategy_id": args.strategy} if args.strategy is not None else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
            **({"window": args.window} if args.window is not None else {}),
        }
        body.setdefault("sr_benchmark_ann", args.sr_benchmark)
        body.setdefault("alpha", args.alpha)
        body.setdefault("use_hac", not args.no_hac)
        body.setdefault("top_n", args.top_n)
        req_model = _parse_model(qapi.MathMetricsRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/metrics", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_metrics_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    elif kind == "factors":
        fac_syms = _split_csv(args.factors)
        body = {
            **spec_dict,
            **({"symbol": args.symbol} if args.symbol else {}),
            **({"strategy_id": args.strategy} if args.strategy is not None else {}),
            **({"factor_symbols": fac_syms} if fac_syms else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
            **({"window": args.window} if args.window is not None else {}),
        }
        req_model = _parse_model(qapi.MathFactorsRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/factors", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_factors_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    elif kind == "vol":
        body = {
            **spec_dict,
            **({"symbol": args.symbol} if args.symbol else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
            **({"window": args.window} if args.window is not None else {}),
        }
        body.setdefault("lam", args.lam)
        body.setdefault("seed_window", args.seed_window)
        body.setdefault("dist", args.dist)
        body.setdefault("fit_mle", not args.no_fit_mle)
        body.setdefault("causal_garch", bool(args.causal_garch))
        body.setdefault("tail_points", args.tail_points)
        req_model = _parse_model(qapi.MathVolRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/vol", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_vol_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    elif kind == "cov":
        syms = _split_csv(args.symbols)
        body = {
            **spec_dict,
            **({"symbols": syms} if syms else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
        }
        body.setdefault("target", args.target)
        body.setdefault("window", args.window)
        req_model = _parse_model(qapi.MathCovRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/cov", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_cov_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    elif kind == "pca":
        syms = _split_csv(args.symbols)
        body = {
            **spec_dict,
            **({"symbols": syms} if syms else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
        }
        body.setdefault("use_ledoit_wolf", not args.no_lw)
        body.setdefault("target", args.target)
        body.setdefault("window", args.window)
        req_model = _parse_model(qapi.MathPcaRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/pca", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_pca_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    elif kind == "stationarity":
        body = {
            **spec_dict,
            **({"symbol": args.symbol} if args.symbol else {}),
            **({"series_key": args.series_key} if args.series_key else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
            **({"window": args.window} if args.window is not None else {}),
        }
        if args.use_returns:
            body["use_returns"] = True
        else:
            pass
        body.setdefault("max_acf_lag", args.max_acf_lag)
        body.setdefault("adf_regression", args.adf_regression)
        body.setdefault("adf_autolag", args.adf_autolag)
        req_model = _parse_model(qapi.MathStationarityRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST", "/api/math/stationarity", json_body=req_model.model_dump(exclude_none=True)
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_stationarity_endpoint(req_model, conn)
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen

    else:
        ca_syms = _split_csv(args.cross_asset_symbols)
        body = {
            **spec_dict,
            **({"strategy_id": args.strategy} if args.strategy is not None else {}),
            **({"event_id": args.event} if args.event is not None else {}),
            **({"cross_asset_symbols": ca_syms} if ca_syms else {}),
            **({"as_of": args.as_of} if args.as_of else {}),
        }
        body.setdefault("basis", args.basis)
        body.setdefault("split", args.split)
        if args.include_cross_asset:
            body["include_cross_asset"] = True
        else:
            pass
        body.setdefault("min_regime_covered_sessions", args.min_regime_sessions)
        req_model = _parse_model(qapi.MathRegimeMatrixRequest, body)
        if use_api:
            data = _client_for(runtime, api_client).request_json(
                "POST",
                "/api/math/regime-matrix",
                json_body=req_model.model_dump(exclude_none=True),
            )
        else:
            assert conn is not None
            try:
                data = qapi.compute_math_regime_matrix_endpoint(req_model, conn).model_dump()
            except HTTPException as exc:
                _translate_http_exc(exc)
        return data.get("as_of"), data, [], gen


def math_markdown(payload: dict[str, Any]) -> str:
    cmd = payload.get("command", "math")
    d = payload["data"]
    lines = markdown_header(f"量化数学 · {cmd}", payload)
    if cmd == "math cross-asset":
        pca = d.get("pca") or {}
        lw = d.get("ledoit_wolf") or {}
        lines += [
            f"- 窗口：{d.get('window')} 交易日 · 收益口径：`{d.get('return_basis')}` · "
            f"标的数：{len(d.get('symbols') or [])}",
            f"- PCA：PC1={num(pca.get('pc1_explained_pct'), 1, '%')} · "
            f"N_eff(Shannon)={num(pca.get('n_eff_shannon'), 2)} · "
            f"吸收率={num(pca.get('absorption_ratio'), 3)} · "
            f"LW δ={num(lw.get('shrinkage_delta'), 3)}",
        ]
        vs = d.get("vol_series") or []
        if vs:
            lines += [
                "",
                *table(
                    ["标的", "年化波动", "EWMA波动", "GARCH波动", "波动拖累", "当前状态"],
                    [
                        [
                            it["symbol"],
                            num(it.get("ann_vol_pct"), 2, "%"),
                            num(it.get("ewma_vol_pct"), 2, "%"),
                            num(it.get("garch_vol_pct"), 2, "%"),
                            num(it.get("vol_drag_pct"), 2, "%"),
                            text(it.get("regime_label")),
                        ]
                        for it in vs
                    ],
                ),
            ]
        else:
            pass
    elif cmd == "math regime-matrix":
        stab = d.get("stability") or {}
        regs = stab.get("regimes") or stab.get("by_regime") or {}
        lines += [
            f"- 划分：`{d.get('split')}` · 状态基线：`{d.get('basis')}` · "
            f"覆盖状态：{stab.get('covered_regimes', 0)}/4",
            "",
        ]
        if regs:
            lines += table(
                ["状态", "交易日", "年化收益", "年化超额", "HAC夏普", "ES95尾险"],
                [
                    [
                        k,
                        str(v.get("n_sessions", 0)),
                        num(v.get("ann_return_pct"), 2, "%"),
                        num(v.get("ann_active_pp"), 2, "pp"),
                        num(v.get("hac_sharpe"), 2),
                        num(v.get("hist_es_95_pct"), 2, "%"),
                    ]
                    for k, v in regs.items()
                ],
            )
        else:
            lines.append("无有效分层结果。")
    else:
        lines.append(
            f"- Schema：`{text(d.get('schema_version'))}` · 样本数：`{text(d.get('n_obs'))}`"
        )
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"
