#!/usr/bin/env python3
"""External isolated 7x24 Loop (b) research orchestrator & Daily Human OOS Review Inbox.

Pure Python 3.12 stdlib (`BARE_IF_LIMIT = 0`), zero secrets, zero private specs, zero
backend LLM calls. Designed to run inside an external isolated research workspace and talk
to TradingBoard strictly via `TB_AGENT_TOKEN` + `--api` (or `--db` in offline tests).

Hard security & statistical-rigor invariants:
1. NEVER reads, forwards, or requires `TB_HUMAN_TOKEN` (explicitly stripped from child env).
2. NEVER calls `promote-check`, `promote`, `publish`, or `full_unsealed` (ZERO OOS access).
3. Two-stage FDR protection:
   - Stage 1: runs zero-ledger `tb {strategies,events} qualify` pre-filter across queued specs.
   - Stage 2: promotes only top Stage-1 survivors into `tb ... qualify --commit` up to a strict
     UTC daily ledger trial budget (`--max-daily-trials`, `DAILY_TRIAL_BUDGET_REACHED`).
4. Soft circuit breaker: touching `<state-dir>/PAUSE` halts new work cleanly without error.
5. Optional zero-context Role-3 counter-thesis hook (`TB_RESEARCH_CRITIC_CMD`) runs ONLY on
   `promote_ready == True` survivors, then emits `<state-dir>/inbox/YYYY-MM-DD.md` with exact
   human-only `TB_HUMAN_TOKEN` commands for manual OOS unseal.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_MAX_DAILY_TRIALS = 5
DEFAULT_MIN_SHARPE = 0.3
DEFAULT_MAX_DD_PCT = 35.0
DEFAULT_MIN_ACTIVE_RATIO = 0.10
DEFAULT_MIN_EPISODES = 5
DEFAULT_MIN_EXCESS_PP = 1.0
DEFAULT_MC_PATHS = 2000
DEFAULT_MC_HORIZON = 252
DEFAULT_SUBPROCESS_TIMEOUT = 600


# ---------------------------------------------------------------------------
# Pure Helpers (Atomic JSON, Canonical Hashing, Scrubbed Agent-Only Env)
# ---------------------------------------------------------------------------


def canonical_spec_hash(payload: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint of a parsed JSON candidate specification."""
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def detect_candidate_kind(payload: dict[str, Any], path: Path) -> str | None:
    """Classify candidate spec as `'strategy'` or `'event'` (fail-closed `None`)."""
    sv = payload.get("schema_version")
    is_strat_payload = (isinstance(sv, str) and sv.startswith("strategy/")) or (
        "universe" in payload and "regime" in payload and "sizing" in payload
    )
    if is_strat_payload:
        return "strategy"
    elif "conditions" in payload and "key" in payload and "prompt_active" in payload:
        return "event"
    elif "strategies" in path.parts:
        return "strategy"
    elif "events" in path.parts:
        return "event"
    else:
        return None


def _scrubbed_agent_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a child subprocess environment with `TB_HUMAN_TOKEN` permanently stripped."""
    env = dict(os.environ)
    env.pop("TB_HUMAN_TOKEN", None)
    env["TB_ACTOR"] = "agent"
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    if extra is not None:
        env.update(extra)
    else:
        pass
    return env


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def load_state(state_path: Path, utc_date: str) -> dict[str, Any]:
    """Load persisted runner state; resets daily counter automatically on UTC date rollover."""
    default_state: dict[str, Any] = {
        "schema_version": "tb.loop_b.state/1",
        "utc_date": utc_date,
        "daily_trials_used": 0,
        "seen_specs": {},
        "last_run_at": None,
        "last_status": None,
    }
    if not state_path.is_file():
        return default_state
    else:
        pass
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state
    if not isinstance(raw, dict):
        return default_state
    else:
        pass
    seen = raw.get("seen_specs")
    clean_seen = dict(seen) if isinstance(seen, dict) else {}
    daily_used = int(raw.get("daily_trials_used") or 0) if raw.get("utc_date") == utc_date else 0
    return {
        "schema_version": "tb.loop_b.state/1",
        "utc_date": utc_date,
        "daily_trials_used": max(0, daily_used),
        "seen_specs": clean_seen,
        "last_run_at": raw.get("last_run_at"),
        "last_status": raw.get("last_status"),
    }


def _discover_queue_files(queue_dir: Path) -> list[Path]:
    if not queue_dir.is_dir():
        return []
    else:
        return sorted(
            p for p in queue_dir.rglob("*.json") if p.is_file() and not p.name.startswith(".")
        )


def _stage1_rank_key(kind: str, data: dict[str, Any]) -> tuple[float, float]:
    obs = (data.get("prefilter") or {}).get("observed") or {}
    if kind == "strategy":
        sharpe = obs.get("dev_sharpe_b")
        mdd = obs.get("dev_max_dd_pct")
        s_val = float(sharpe) if isinstance(sharpe, (int, float)) else -1e9
        m_val = -float(mdd) if isinstance(mdd, (int, float)) else -1e9
        return (s_val, m_val)
    else:
        excess = obs.get("stat_obs_pp")
        eps = obs.get("n_episodes_dev")
        e_val = float(excess) if isinstance(excess, (int, float)) else -1e9
        n_val = float(eps) if isinstance(eps, (int, float)) else -1e9
        return (e_val, n_val)


def _fmt_num(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return "—"
    else:
        return f"{float(val):.{digits}f}{suffix}"


# ---------------------------------------------------------------------------
# Subprocess Invocations (`tb qualify`, optional Generator & Role-3 Critic)
# ---------------------------------------------------------------------------


def _run_generator_hook(
    cmd_str: str,
    *,
    queue_dir: Path,
    state_dir: Path,
    utc_date: str,
    timeout: int,
) -> dict[str, Any]:
    env = _scrubbed_agent_env(
        {
            "TB_QUEUE_DIR": str(queue_dir),
            "TB_STATE_DIR": str(state_dir),
            "TB_UTC_DATE": utc_date,
        }
    )
    argv = shlex.split(cmd_str)
    proc = subprocess.run(
        argv,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return {
        "invoked": True,
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout.strip()[-400:],
        "stderr_tail": proc.stderr.strip()[-400:],
    }


def _invoke_tb_qualify(
    tb_prefix: list[str],
    *,
    kind: str,
    spec_path: Path,
    api_url: str | None,
    db_path: Path | None,
    commit: bool,
    max_daily_trials: int,
    budget_file: Path,
    args: argparse.Namespace,
) -> tuple[int, dict[str, Any] | None, str]:
    subcmd = "strategies" if kind == "strategy" else "events"
    argv: list[str] = [*tb_prefix, subcmd, "qualify", "--spec", str(spec_path), "--compact"]
    if api_url is not None:
        argv.extend(["--api", api_url])
    elif db_path is not None:
        argv.extend(["--db", str(db_path)])
    else:
        pass

    if kind == "strategy":
        argv.extend(
            [
                "--min-sharpe",
                str(args.min_sharpe),
                "--max-dd-pct",
                str(args.max_dd_pct),
                "--min-active-ratio",
                str(args.min_active_ratio),
                "--mc-paths",
                str(args.mc_paths),
                "--mc-horizon",
                str(args.mc_horizon),
            ]
        )
    else:
        argv.extend(
            [
                "--min-episodes",
                str(args.min_episodes),
                "--min-excess-pp",
                str(args.min_excess_pp),
            ]
        )

    if commit:
        argv.extend(
            [
                "--commit",
                "--max-daily-trials",
                str(max_daily_trials),
                "--budget-file",
                str(budget_file),
            ]
        )
    else:
        pass

    if args.dry_run:
        argv.append("--dry-run")
    else:
        pass

    proc = subprocess.run(
        argv,
        env=_scrubbed_agent_env(),
        capture_output=True,
        text=True,
        timeout=int(args.timeout),
        check=False,
    )
    parsed: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            obj = json.loads(proc.stdout)
            if isinstance(obj, dict):
                parsed = obj
            else:
                pass
        except ValueError:
            parsed = None
    else:
        pass
    return proc.returncode, parsed, proc.stderr.strip()


def _run_role3_critic(
    cmd_str: str,
    *,
    kind: str,
    spec_path: Path,
    spec_payload: dict[str, Any],
    qualify_data: dict[str, Any],
    state_dir: Path,
    timeout: int,
) -> dict[str, Any]:
    """Invoke zero-context Role-3 counter-thesis critic ONLY on promote_ready survivors."""
    critic_bundle = {
        "schema_version": "tb.loop_b.critic_input/1",
        "kind": kind,
        "spec_name": spec_payload.get("name"),
        "spec_file": spec_path.name,
        "spec": spec_payload,
        "qualify_scorecard": qualify_data,
        "mandatory_questions": [
            "failure_regime",
            "crisis_tail_pain",
            "pseudo_diversification",
            "observable_kill_switch",
        ],
    }
    input_json = json.dumps(critic_bundle, ensure_ascii=False, indent=2)
    tmp_in = state_dir / f".critic_in_{os.getpid()}.json"
    _atomic_write_text(tmp_in, input_json)
    try:
        env = _scrubbed_agent_env({"TB_CRITIC_INPUT_JSON": str(tmp_in)})
        argv = shlex.split(cmd_str)
        proc = subprocess.run(
            argv,
            input=input_json,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    finally:
        with contextlib.suppress(OSError):
            tmp_in.unlink(missing_ok=True)

    raw_out = proc.stdout.strip()
    if proc.returncode != 0:
        return {
            "invoked": True,
            "ok": False,
            "verdict": "error",
            "memo": proc.stderr.strip() or f"critic exited with code {proc.returncode}",
        }
    else:
        pass

    try:
        parsed = json.loads(raw_out)
        if isinstance(parsed, dict):
            return {
                "invoked": True,
                "ok": True,
                "verdict": str(parsed.get("verdict") or "reviewed"),
                "memo": str(parsed.get("memo") or parsed.get("summary") or raw_out[:800]),
                "details": parsed,
            }
        else:
            pass
    except ValueError:
        pass

    return {
        "invoked": True,
        "ok": True,
        "verdict": "reviewed",
        "memo": raw_out[:1200] if raw_out else "(empty critic output)",
    }


# ---------------------------------------------------------------------------
# Daily Human OOS Review Inbox Renderer
# ---------------------------------------------------------------------------


def render_daily_inbox(summary: dict[str, Any]) -> str:
    """Render crisp Daily Human OOS Review Inbox Markdown (`<state-dir>/inbox/YYYY-MM-DD.md`)."""
    utc_date = summary["utc_date"]
    counts = summary["counts"]
    budget = summary["budget"]
    transport = summary["transport"]
    lines: list[str] = [
        f"# Daily Human OOS Review Inbox · {utc_date}",
        "",
        "> **Strict Isolation Notice**: This digest was generated by automated Loop (b) using "
        "`TB_AGENT_TOKEN` only (`oos_accessed=false`). **Zero OOS data has been unsealed.**",
        "> **Anti-Cognitive-Surrender Order**: Inspect raw TradingBoard Tearsheet, crisis anatomy, "
        "MC fan/histograms, and `/market` cross-asset $N_{\\text{eff}}$ **before** reading the "
        "Role-3 counter-thesis memo or executing any `TB_HUMAN_TOKEN` command below.",
        "",
        "## Run Summary",
        "",
        f"- Generated (UTC): `{summary['generated_at']}`",
        f"- Transport: `{transport}` · Status: `{summary['status']}` · `oos_accessed=false`",
        f"- Daily Stage-2 Trial Budget (UTC): `{budget['used_after']}/{budget['max_daily_trials']}`"
        + (" (`DAILY_TRIAL_BUDGET_REACHED`)" if budget["reached"] else ""),
        f"- Queue Scanned: `{counts['queued']}` | Deduplicated: `{counts['skipped_seen']}` | "
        f"Invalid: `{counts['invalid']}`",
        f"- Stage-1 Screened: `{counts['stage1_screened']}` | "
        f"Stage-1 Rejected (0 ledger rows): `{counts['stage1_rejected']}` | "
        f"Stage-1 Passed: `{counts['stage1_passed']}`",
        f"- Stage-2 Committed: `{counts['stage2_committed']}` | "
        f"Deferred (Budget): `{counts['deferred_budget']}` | "
        f"**Promote-Ready Survivors**: `{counts['promote_ready']}`",
        "",
    ]

    survivors: list[dict[str, Any]] = summary.get("survivors") or []
    lines.append("## Promote-Ready Survivors (Awaiting Human OOS Unseal)")
    lines.append("")
    if not survivors:
        lines.append("_No new `promote_ready=true` survivors in this run._")
        lines.append("")
    else:
        for item in survivors:
            qd = item["qualify_data"]
            kind = item["kind"]
            title = item["name"] or item["file"]
            lines.append(f"### [{kind.upper()}] {title} (`{item['spec_hash'][:12]}`)")
            lines.append("")
            if kind == "strategy":
                s2 = qd.get("stage2") or {}
                obs = (qd.get("prefilter") or {}).get("observed") or {}
                strat_id = qd.get("strategy_id")
                worst_dd = _fmt_num(s2.get("worst_mc_mdd_p95_pct"), 2, "%")
                dd_lim = _fmt_num(s2.get("max_tolerable_dd_pct"), 2, "%")
                lines.extend(
                    [
                        f"- Strategy ID: `#{strat_id}` (`{qd.get('strategy_key')}`) · "
                        f"Dev Span: `{qd.get('dev_start')}` → `{qd.get('dev_end')}` "
                        f"({qd.get('n_sessions_dev')} sessions)",
                        f"- Dev Stage-B HAC Sharpe: `{_fmt_num(obs.get('dev_sharpe_b'), 3)}` · "
                        f"Dev CAGR: `{_fmt_num(obs.get('dev_cagr_b_pct'), 2, '%')}` · "
                        f"Dev MaxDD: `{_fmt_num(obs.get('dev_max_dd_pct'), 2, '%')}`",
                        f"- D2 Hard Gate: `MinTRL={s2.get('min_trl_passed')}` · "
                        f"`regime_collapse={s2.get('regime_collapse_detected')}` · "
                        f"**Worst MC P95 MaxDD**: `{worst_dd}` (`{s2.get('worst_mc_engine')}`) "
                        f"vs limit `{dd_lim}`",
                    ]
                )
            else:
                s2 = qd.get("stage2") or {}
                ev_id = qd.get("event_id")
                lines.extend(
                    [
                        f"- Event ID: `#{ev_id}` (`{qd.get('event_key')}`) · "
                        f"Family: `{qd.get('hypothesis_family')}`",
                        f"- Dev Episodes: `{s2.get('n_episodes_dev')}` · "
                        f"Dev Excess Mean: `{_fmt_num(s2.get('stat_obs_pp'), 2, ' pp')}` · "
                        f"p-value: `{_fmt_num(s2.get('p_value'), 4)}` · "
                        f"FDR q: `{_fmt_num(s2.get('fdr_q'), 4)}`",
                    ]
                )

            critic = item.get("critic")
            if isinstance(critic, dict) and critic.get("invoked"):
                lines.append(f"- Role-3 Counter-Thesis Verdict: **`{critic.get('verdict')}`**")
                memo_txt = str(critic.get("memo") or "").strip()
                if memo_txt:
                    lines.append(f"  > {memo_txt.splitlines()[0]}")
                else:
                    pass
            else:
                lines.append(
                    "- Role-3 Counter-Thesis Verdict: _Not configured "
                    "(`TB_RESEARCH_CRITIC_CMD` unset); "
                    "run manual zero-context Role-3 review before OOS unseal._"
                )

            human_cmd = qd.get("human_next_command")
            lines.extend(["", "**Human-Only OOS Unseal & Promotion Commands**:", "", "```bash"])
            if human_cmd:
                lines.append(str(human_cmd))
            else:
                pass
            if kind == "strategy" and qd.get("strategy_id") is not None:
                sid = qd["strategy_id"]
                lines.append("# Only AFTER promote-check passes OOS & human approves:")
                lines.append(
                    f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb strategies promote {sid} "
                    f"--confirm-publish{item.get('transport_suffix', '')}"
                )
            elif kind == "event" and qd.get("event_id") is not None:
                eid = qd["event_id"]
                lines.append("# Only AFTER promote-check passes OOS & human approves:")
                lines.append(
                    f"TB_HUMAN_TOKEN=<TB_HUMAN_TOKEN> tb events publish {eid} "
                    f"--confirm-publish{item.get('transport_suffix', '')}"
                )
            else:
                pass
            lines.extend(["```", ""])

    stage2_failed: list[dict[str, Any]] = summary.get("stage2_failed") or []
    if stage2_failed:
        lines.extend(
            [
                "## Stage-2 Qualification Failures",
                "",
                "| Kind | File | Spec Hash | Stage | Failing Gates |",
                "|---|---|---|---|---|",
            ]
        )
        for item in stage2_failed:
            qd = item["qualify_data"]
            gates = ", ".join(g.get("code", "") for g in (qd.get("failing_gates") or [])) or "—"
            lines.append(
                f"| {item['kind']} | `{item['file']}` | `{item['spec_hash'][:12]}` | "
                f"`{qd.get('stage')}` | `{gates}` |"
            )
        lines.append("")
    else:
        pass

    stage1_rejected: list[dict[str, Any]] = summary.get("stage1_rejected") or []
    if stage1_rejected:
        lines.extend(
            [
                "## Stage-1 Zero-Ledger Rejections (0 FDR Cost)",
                "",
                "| Kind | File | Spec Hash | Reasons |",
                "|---|---|---|---|",
            ]
        )
        for item in stage1_rejected:
            qd = item["qualify_data"]
            reasons = "; ".join((qd.get("prefilter") or {}).get("failed_reasons") or []) or "—"
            lines.append(
                f"| {item['kind']} | `{item['file']}` | `{item['spec_hash'][:12]}` | {reasons} |"
            )
        lines.append("")
    else:
        pass

    deferred: list[dict[str, Any]] = summary.get("deferred_budget") or []
    if deferred:
        lines.extend(
            [
                "## Deferred by Daily Trial Budget (`DAILY_TRIAL_BUDGET_REACHED`)",
                "",
                *(
                    f"- `{item['file']}` (`{item['kind']}`, `{item['spec_hash'][:12]}`)"
                    for item in deferred
                ),
                "",
            ]
        )
    else:
        pass

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Main Orchestration Cycle
# ---------------------------------------------------------------------------


def run_cycle(args: argparse.Namespace) -> dict[str, Any]:
    """Execute one complete 2-stage Loop (b) research cycle."""
    now_utc = datetime.now(UTC)
    utc_date = args.utc_date.strip() if args.utc_date else now_utc.date().isoformat()
    generated_at = now_utc.isoformat(timespec="seconds")

    queue_dir: Path = args.queue_dir
    state_dir: Path = args.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    pause_file = state_dir / "PAUSE"
    state_path = state_dir / "state.json"
    budget_file = state_dir / "budget.json"
    inbox_path = state_dir / "inbox" / f"{utc_date}.md"

    if args.api and args.db:
        raise ValueError("--api and --db are mutually exclusive")
    else:
        pass

    transport_label = f"api:{args.api}" if args.api else (f"db:{args.db}" if args.db else "default")
    transport_suffix = f" --api {args.api}" if args.api else (f" --db {args.db}" if args.db else "")

    state = load_state(state_path, utc_date)
    max_daily = int(args.max_daily_trials)

    if pause_file.exists():
        summary = {
            "schema_version": "tb.loop_b.run/1",
            "status": "paused",
            "utc_date": utc_date,
            "generated_at": generated_at,
            "transport": transport_label,
            "oos_accessed": False,
            "pause_file": str(pause_file),
            "inbox_path": str(inbox_path),
            "budget": {
                "max_daily_trials": max_daily,
                "used_before": state["daily_trials_used"],
                "used_after": state["daily_trials_used"],
                "reached": state["daily_trials_used"] >= max_daily,
            },
            "counts": {
                "queued": 0,
                "skipped_seen": 0,
                "invalid": 0,
                "stage1_screened": 0,
                "stage1_rejected": 0,
                "stage1_passed": 0,
                "stage2_committed": 0,
                "deferred_budget": 0,
                "promote_ready": 0,
                "errors": 0,
            },
            "survivors": [],
            "stage2_failed": [],
            "stage1_rejected": [],
            "deferred_budget": [],
            "errors": [],
        }
        return summary
    else:
        pass

    # Optional pluggable generator hook.
    generator_cmd = args.generator_cmd or os.environ.get("TB_RESEARCH_GENERATOR_CMD", "").strip()
    generator_result: dict[str, Any] | None = None
    if generator_cmd:
        generator_result = _run_generator_hook(
            generator_cmd,
            queue_dir=queue_dir,
            state_dir=state_dir,
            utc_date=utc_date,
            timeout=int(args.timeout),
        )
    else:
        pass

    critic_cmd = args.critic_cmd or os.environ.get("TB_RESEARCH_CRITIC_CMD", "").strip()
    tb_prefix = shlex.split(args.tb_cmd)
    queue_files = _discover_queue_files(queue_dir)

    skipped_seen = 0
    invalid_count = 0
    stage1_screened = 0
    stage1_passed_items: list[dict[str, Any]] = []
    stage1_rejected_items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    seen_specs: dict[str, Any] = state["seen_specs"]
    used_before = int(state["daily_trials_used"])
    used_now = used_before

    # Stage 1: Zero-ledger pre-filter across all unseen queued candidates.
    for path in queue_files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            invalid_count += 1
            errors.append({"file": path.name, "stage": "parse", "error": str(exc)})
            continue

        if not isinstance(payload, dict):
            invalid_count += 1
            errors.append(
                {"file": path.name, "stage": "parse", "error": "top-level JSON must be object"}
            )
            continue
        else:
            pass

        kind = detect_candidate_kind(payload, path)
        if kind is None:
            invalid_count += 1
            errors.append(
                {"file": path.name, "stage": "classify", "error": "unrecognized spec kind"}
            )
            continue
        else:
            pass

        c_hash = canonical_spec_hash(payload)
        if not args.reprocess and c_hash in seen_specs:
            seen_entry = seen_specs[c_hash]
            prev_status = seen_entry.get("status") if isinstance(seen_entry, dict) else None
            if prev_status != "deferred_budget":
                skipped_seen += 1
                continue
            else:
                pass
        else:
            pass

        rc, env_obj, stderr_txt = _invoke_tb_qualify(
            tb_prefix,
            kind=kind,
            spec_path=path,
            api_url=args.api,
            db_path=args.db,
            commit=False,
            max_daily_trials=max_daily,
            budget_file=budget_file,
            args=args,
        )
        if rc != 0 or not isinstance(env_obj, dict) or not isinstance(env_obj.get("data"), dict):
            errors.append(
                {
                    "file": path.name,
                    "kind": kind,
                    "spec_hash": c_hash,
                    "stage": "stage1",
                    "returncode": rc,
                    "error": stderr_txt or "invalid JSON envelope from tb qualify",
                }
            )
            continue
        else:
            pass

        stage1_screened += 1
        qdata = dict(env_obj["data"])
        record = {
            "file": path.name,
            "path": path,
            "kind": kind,
            "name": str(payload.get("name") or payload.get("key") or path.stem),
            "spec_hash": c_hash,
            "tb_spec_hash": str(qdata.get("spec_hash") or c_hash),
            "spec_payload": payload,
            "qualify_data": qdata,
            "transport_suffix": transport_suffix,
        }
        if (qdata.get("prefilter") or {}).get("passed") is True:
            stage1_passed_items.append(record)
        else:
            stage1_rejected_items.append(record)
            seen_specs[c_hash] = {
                "status": "prefilter_rejected",
                "kind": kind,
                "file": path.name,
                "utc_date": utc_date,
                "ledger_touched": False,
            }

    # Rank Stage-1 survivors best-first before allocating scarce UTC daily Stage-2 trial budget.
    stage1_passed_items.sort(
        key=lambda rec: _stage1_rank_key(rec["kind"], rec["qualify_data"]),
        reverse=True,
    )

    survivors: list[dict[str, Any]] = []
    stage2_failed: list[dict[str, Any]] = []
    deferred_budget: list[dict[str, Any]] = []
    stage2_committed = 0
    budget_reached = used_now >= max_daily

    # Stage 2: Budget-capped D2 qualification (`--commit`).
    for rec in stage1_passed_items:
        if used_now >= max_daily:
            budget_reached = True
            deferred_budget.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "deferred_budget",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            continue
        else:
            pass

        rc2, env2, err2 = _invoke_tb_qualify(
            tb_prefix,
            kind=rec["kind"],
            spec_path=rec["path"],
            api_url=args.api,
            db_path=args.db,
            commit=True,
            max_daily_trials=max_daily,
            budget_file=budget_file,
            args=args,
        )
        if rc2 != 0 or not isinstance(env2, dict) or not isinstance(env2.get("data"), dict):
            errors.append(
                {
                    "file": rec["file"],
                    "kind": rec["kind"],
                    "spec_hash": rec["spec_hash"],
                    "stage": "stage2",
                    "returncode": rc2,
                    "error": err2 or "invalid JSON envelope from tb qualify --commit",
                }
            )
            continue
        else:
            pass

        qdata2 = dict(env2["data"])
        rec["qualify_data"] = qdata2

        if qdata2.get("stage") == "budget_exhausted" or (qdata2.get("budget") or {}).get("blocked"):
            budget_reached = True
            used_now = max(used_now, max_daily)
            deferred_budget.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "deferred_budget",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": False,
            }
            continue
        else:
            pass

        if qdata2.get("ledger_touched"):
            used_now += 1
        else:
            pass
        if not args.dry_run:
            stage2_committed += 1
        else:
            pass

        if qdata2.get("promote_ready") is True:
            critic_res: dict[str, Any] | None = None
            if critic_cmd:
                critic_res = _run_role3_critic(
                    critic_cmd,
                    kind=rec["kind"],
                    spec_path=rec["path"],
                    spec_payload=rec["spec_payload"],
                    qualify_data=qdata2,
                    state_dir=state_dir,
                    timeout=int(args.timeout),
                )
            else:
                pass
            rec["critic"] = critic_res
            survivors.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": "promote_ready",
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": bool(qdata2.get("ledger_touched")),
                "strategy_id": qdata2.get("strategy_id"),
                "event_id": qdata2.get("event_id"),
            }
        else:
            stage2_failed.append(rec)
            seen_specs[rec["spec_hash"]] = {
                "status": str(qdata2.get("stage") or "qualification_failed"),
                "kind": rec["kind"],
                "file": rec["file"],
                "utc_date": utc_date,
                "ledger_touched": bool(qdata2.get("ledger_touched")),
            }

    if used_now >= max_daily:
        budget_reached = True
    else:
        pass

    status = "DAILY_TRIAL_BUDGET_REACHED" if (budget_reached and deferred_budget) else "ok"
    state["daily_trials_used"] = used_now
    state["last_run_at"] = generated_at
    state["last_status"] = status
    if not args.dry_run:
        _atomic_write_json(state_path, state)
    else:
        pass

    def _public_rec(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "file": r["file"],
            "kind": r["kind"],
            "name": r["name"],
            "spec_hash": r["spec_hash"],
            "tb_spec_hash": r["tb_spec_hash"],
            "transport_suffix": r["transport_suffix"],
            "qualify_data": r["qualify_data"],
            "critic": r.get("critic"),
        }

    summary = {
        "schema_version": "tb.loop_b.run/1",
        "status": status,
        "utc_date": utc_date,
        "generated_at": generated_at,
        "transport": transport_label,
        "oos_accessed": False,
        "inbox_path": str(inbox_path),
        "generator": generator_result,
        "budget": {
            "max_daily_trials": max_daily,
            "used_before": used_before,
            "used_after": used_now,
            "reached": budget_reached,
        },
        "counts": {
            "queued": len(queue_files),
            "skipped_seen": skipped_seen,
            "invalid": invalid_count,
            "stage1_screened": stage1_screened,
            "stage1_rejected": len(stage1_rejected_items),
            "stage1_passed": len(stage1_passed_items),
            "stage2_committed": stage2_committed,
            "deferred_budget": len(deferred_budget),
            "promote_ready": len(survivors),
            "errors": len(errors),
        },
        "survivors": [_public_rec(r) for r in survivors],
        "stage2_failed": [_public_rec(r) for r in stage2_failed],
        "stage1_rejected": [_public_rec(r) for r in stage1_rejected_items],
        "deferred_budget": [_public_rec(r) for r in deferred_budget],
        "errors": errors,
    }

    inbox_md = render_daily_inbox(summary)
    if not args.dry_run:
        _atomic_write_text(inbox_path, inbox_md)
    else:
        pass
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loop_b_runner",
        description=(
            "TradingBoard External 7x24 Loop (b) Research Orchestrator "
            "(strictly TB_AGENT_TOKEN / Dev-only, zero OOS access)."
        ),
    )
    parser.add_argument(
        "--queue-dir",
        type=Path,
        required=True,
        help="Directory holding candidate strategy/event JSON specifications",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        required=True,
        help="State directory storing PAUSE, state.json, budget.json, and inbox/YYYY-MM-DD.md",
    )
    parser.add_argument(
        "--api",
        default=None,
        help="TradingBoard HTTP API base URL (mutually exclusive with --db)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Direct SQLite DB path for offline/isolated tests (mutually exclusive with --api)",
    )
    parser.add_argument(
        "--tb-cmd",
        default="tb",
        help="Command prefix to execute TradingBoard CLI (default: 'tb')",
    )
    parser.add_argument(
        "--max-daily-trials",
        type=int,
        default=DEFAULT_MAX_DAILY_TRIALS,
        help=f"UTC daily Stage-2 ledger trial cap (default: {DEFAULT_MAX_DAILY_TRIALS})",
    )
    parser.add_argument("--min-sharpe", type=float, default=DEFAULT_MIN_SHARPE)
    parser.add_argument("--max-dd-pct", type=float, default=DEFAULT_MAX_DD_PCT)
    parser.add_argument("--min-active-ratio", type=float, default=DEFAULT_MIN_ACTIVE_RATIO)
    parser.add_argument("--min-episodes", type=int, default=DEFAULT_MIN_EPISODES)
    parser.add_argument("--min-excess-pp", type=float, default=DEFAULT_MIN_EXCESS_PP)
    parser.add_argument("--mc-paths", type=int, default=DEFAULT_MC_PATHS)
    parser.add_argument("--mc-horizon", type=int, default=DEFAULT_MC_HORIZON)
    parser.add_argument(
        "--generator-cmd",
        default=None,
        help="Optional pluggable candidate generator command (overrides TB_RESEARCH_GENERATOR_CMD)",
    )
    parser.add_argument(
        "--critic-cmd",
        default=None,
        help="Optional zero-context Role-3 critic command (overrides TB_RESEARCH_CRITIC_CMD)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_SUBPROCESS_TIMEOUT,
        help=f"Subprocess timeout seconds (default: {DEFAULT_SUBPROCESS_TIMEOUT})",
    )
    parser.add_argument(
        "--utc-date",
        default=None,
        help="Optional deterministic UTC date YYYY-MM-DD override (for tests/replays)",
    )
    parser.add_argument(
        "--reprocess",
        action="store_true",
        help="Re-screen specs already recorded in state.json",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute a single research cycle and exit (for systemd oneshot/timer)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview Stage-1/Stage-2 execution without mutating state.json, inbox, or DB",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit structured run summary JSON to stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_daily_trials < 1:
        parser.error("--max-daily-trials must be >= 1")
    else:
        pass
    try:
        summary = run_cycle(args)
    except ValueError as exc:
        sys.stderr.write(f"loop_b_runner error: {exc}\n")
        return 2

    if args.json_output:
        sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    else:
        c = summary["counts"]
        b = summary["budget"]
        sys.stdout.write(
            f"[loop_b] status={summary['status']} utc={summary['utc_date']} "
            f"queued={c['queued']} s1_pass={c['stage1_passed']} s1_rej={c['stage1_rejected']} "
            f"s2_commit={c['stage2_committed']} promote_ready={c['promote_ready']} "
            f"budget={b['used_after']}/{b['max_daily_trials']} inbox={summary['inbox_path']}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
