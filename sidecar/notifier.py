"""100% stdlib Open-Source SMTP / Gmail Morning Digest & Real-Time Alert Pusher.

CLI usage:
    python -m sidecar.notifier --mode morning [--dry-run] [--tb-url ...] [--sidecar-url ...]
    python -m sidecar.notifier --mode alerts  [--dry-run] [--tb-url ...] [--state-file ...]

Security & hard isolation invariants (`BARE_IF_LIMIT = 0`):
- Zero third-party dependencies (100% Python stdlib: `urllib.request`, `smtplib`, `ssl`, `email`).
- Refuses to run fail-closed if `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`
  is set in the process environment.
- Strictly read-only `GET` requests to Core (`/api/*` via `X-TB-Agent-Token`) and optional Sidecar
  (`/ai/morning-brief`), blocking any OOS/promote/publish/unseal path.
- Fail-closed outgoing privacy wall: validates subject, plain-text body, and HTML body NEVER
  contain personal dollar/balance amounts, broker account IDs, local home/system paths, or
  leaked credentials before any SMTP connection is opened.
- Standard vendor-neutral SMTP (`TB_SMTP_HOST` default `smtp.gmail.com`, `TB_SMTP_PORT` default
  `587` STARTTLS or `465` implicit SSL, `TB_SMTP_PASSWORD_FILE` preferred over `TB_SMTP_PASSWORD`).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import os
import re
import smtplib
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Literal

DEFAULT_TB_API_URL = "http://127.0.0.1:4200"
DEFAULT_SIDECAR_URL = "http://127.0.0.1:4201"
DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 587
DEFAULT_HTTP_TIMEOUT_SECONDS = 15.0
DEFAULT_SMTP_TIMEOUT_SECONDS = 20.0
DEFAULT_DEDUP_HOURS = 24.0
DEFAULT_STATE_FILENAME = "notifier_state.json"

FORBIDDEN_NOTIFIER_ENV_KEYS: frozenset[str] = frozenset(
    {
        "TB_HUMAN_TOKEN",
        "TB_WRITE_TOKEN",
        "GITHUB_TOKEN",
        "GH_TOKEN",
    }
)

_FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "promote",
    "publish",
    "unseal",
    "full_unsealed",
    "..",
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\ufeff]")
_HEADER_CRLF_RE = re.compile(r"[\r\n]+")
_EMAIL_ADDR_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")

# Fail-closed outgoing privacy wall patterns (never allow personal dollars, accounts, paths, keys).
_PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "local_filesystem_path",
        re.compile(
            r"(?:/[Uu]sers/|/[Hh]ome/|[A-Za-z]:\\|\.local/|file://|"
            r"(?:^|[\s'\"(=:])/(?:etc|var/lib|private|root)/[A-Za-z0-9._/-]*)"
        ),
    ),
    (
        "broker_account_id",
        re.compile(r"\bD?U[0-9]{6,10}\b"),
    ),
    (
        "forbidden_portfolio_field",
        re.compile(
            r"\b(?:market_value_usd|free_cash_usd|cash_usd|net_liquidation|nlv|"
            r"cost_basis|avg_cost|unrealized_pnl|realized_pnl|buying_power|"
            r"equity_usd|dollar_value|account_id|account_number)\b|"
            r"持仓金额|账户净值|账面盈亏|可用现金美元|持仓股数",
            re.IGNORECASE,
        ),
    ),
    (
        "currency_dollar_amount",
        re.compile(
            r"(?:\$[0-9][0-9,]*(?:\.[0-9]+)?(?:\s*[kKmMbBtT])?|"
            r"\b(?:USD|CNY|RMB)\s*[0-9][0-9,]*(?:\.[0-9]+)?|"
            r"[0-9][0-9,]*(?:\.[0-9]+)?\s*(?:USD|CNY|RMB|美元|人民币)\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_or_key_material",
        re.compile(
            r"(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|"
            r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|"
            r"\bTB_HUMAN_TOKEN\b|\bTB_WRITE_TOKEN\b|\bTB_SMTP_PASSWORD\b)"
        ),
    ),
)

_STATE_BADGE_MAP: dict[str, tuple[str, str, str]] = {
    "state_1_normal_hedge": ("State 1 · 常态对冲", "#10B981", "normal"),
    "state_2_centripetal": ("State 2 · 向心去杠杆警报", "#F43F5E", "high"),
    "state_3_macro_washout": ("State 3 · 宏观深度出清", "#F59E0B", "alert"),
    "unknown": ("状态未知（缺核心输入）", "#94A3B8", "neutral"),
}


class NotifierError(RuntimeError):
    """Base error for `sidecar.notifier`."""


class NotifierIsolationError(NotifierError):
    """Raised fail-closed when privileged env tokens or forbidden paths are detected."""


class NotifierPrivacyError(NotifierError):
    """Raised fail-closed when outgoing email text violates the hard privacy wall."""


class NotifierConfigError(NotifierError):
    """Raised when SMTP or URL configuration is missing or invalid."""


class NotifierDeliveryError(NotifierError):
    """Raised when SMTP transport delivery fails."""


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str
    password: str
    sender: str
    recipients: tuple[str, ...]
    security: Literal["starttls", "ssl"]
    timeout: float = DEFAULT_SMTP_TIMEOUT_SECONDS


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text_body: str
    html_body: str
    as_of: str | None
    mode: Literal["morning", "alerts"]
    metadata: dict[str, Any]


@dataclass(frozen=True)
class AlertItem:
    fingerprint: str
    kind: Literal["state_2_centripetal", "watchlist_trigger", "pending_dossier"]
    severity: Literal["critical", "high", "medium"]
    title: str
    detail: str
    symbol: str | None = None
    as_of: str | None = None


def validate_notifier_environment(environ: Mapping[str, str] | None = None) -> None:
    """Fail-closed guard rejecting privileged human/write/VCS tokens in process env."""
    env = os.environ if environ is None else environ
    found: list[str] = []
    for key in sorted(FORBIDDEN_NOTIFIER_ENV_KEYS):
        val = str(env.get(key) or "").strip()
        if val:
            found.append(key)
        else:
            pass
    if found:
        joined = ", ".join(found)
        raise NotifierIsolationError(
            f"Notifier refuses to run with forbidden privileged env var(s): {joined}"
        )
    else:
        pass


def _clean_text(value: Any, *, max_len: int = 400) -> str:
    cleaned = _CONTROL_CHAR_RE.sub("", str(value or "")).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    else:
        return cleaned


def _clean_header_value(value: str, *, field_name: str) -> str:
    cleaned = _HEADER_CRLF_RE.sub(" ", _CONTROL_CHAR_RE.sub("", value)).strip()
    if not cleaned:
        raise NotifierConfigError(f"Email header {field_name} cannot be empty")
    else:
        return cleaned


def _validate_http_base_url(raw_url: str, *, label: str, fallback: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return fallback
    else:
        pass
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise NotifierConfigError(f"Invalid {label}: {raw_url!r}")
    else:
        return cleaned


def _validate_optional_dashboard_url(raw_url: str | None) -> str | None:
    if raw_url is None:
        return None
    else:
        pass
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return None
    else:
        pass
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise NotifierConfigError(f"Invalid TB_DASHBOARD_URL: {raw_url!r}")
    else:
        return cleaned


def _validate_readonly_path(path: str, *, allowed_prefix: str) -> str:
    decoded = path
    for _ in range(3):
        next_decoded = urllib.parse.unquote(decoded)
        if next_decoded == decoded:
            break
        else:
            decoded = next_decoded
    if not path.startswith(allowed_prefix) or not decoded.startswith(allowed_prefix):
        raise NotifierIsolationError(
            f"Notifier read client only allows {allowed_prefix}* paths (got {path!r})"
        )
    else:
        pass
    raw_lower = path.lower()
    decoded_lower = decoded.lower()
    for bad in _FORBIDDEN_PATH_TOKENS:
        if bad in raw_lower or bad in decoded_lower:
            raise NotifierIsolationError(
                f"Notifier blocked privileged/OOS path {path!r} (matched {bad!r})"
            )
        else:
            pass
    return path


def scrub_sensitive_text(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Redact any forbidden dollar/account/local-path/secret patterns from a text fragment."""
    scrubbed = text
    for _name, pattern in _PRIVACY_PATTERNS:
        scrubbed = pattern.sub("[REDACTED]", scrubbed)
    for secret in extra_secrets:
        cleaned = str(secret or "").strip()
        if len(cleaned) >= 6 and cleaned in scrubbed:
            scrubbed = scrubbed.replace(cleaned, "[REDACTED]")
        else:
            pass
    return scrubbed


def validate_outgoing_privacy(
    *,
    subject: str,
    text_body: str,
    html_body: str,
    extra_secrets: Sequence[str] = (),
) -> None:
    """Fail-closed outgoing privacy wall checking subject, plain-text, and HTML bodies."""
    sections = (
        ("subject", subject),
        ("text_body", text_body),
        ("html_body", html_body),
    )
    for section_name, content in sections:
        for rule_name, pattern in _PRIVACY_PATTERNS:
            if pattern.search(content) is not None:
                raise NotifierPrivacyError(
                    f"Outgoing email {section_name} blocked by privacy wall ({rule_name})"
                )
            else:
                pass
        for secret in extra_secrets:
            cleaned = str(secret or "").strip()
            if len(cleaned) >= 6 and cleaned in content:
                raise NotifierPrivacyError(
                    f"Outgoing email {section_name} blocked by privacy wall (runtime_secret_echo)"
                )
            else:
                pass


class _ReadOnlyJsonClient:
    """Minimal pure-stdlib read-only HTTP GET JSON client."""

    def __init__(
        self,
        *,
        base_url: str,
        allowed_prefix: str,
        agent_token: str = "",
        timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = base_url
        self.allowed_prefix = allowed_prefix
        self._agent_token = agent_token.strip()
        self.timeout = float(timeout)
        self._opener = urllib.request.urlopen if opener is None else opener

    def get_json(self, path: str) -> tuple[int, Any | None, str | None]:
        """Return `(http_status, parsed_json, error_note)` cleanly on HTTP/transport errors."""
        safe_path = _validate_readonly_path(path, allowed_prefix=self.allowed_prefix)
        url = f"{self.base_url}{safe_path}"
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "X-TB-Actor": "agent",
            "User-Agent": "TradingBoard-Notifier/8.0",
        }
        if self._agent_token and self.allowed_prefix == "/api/":
            headers["X-TB-Agent-Token"] = self._agent_token
        else:
            pass
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw_bytes = resp.read()
                resp_headers = getattr(resp, "headers", None)
                encoding = (
                    str(resp_headers.get("Content-Encoding") or "").lower()
                    if resp_headers is not None
                    else ""
                )
        except urllib.error.HTTPError as exc:
            return int(exc.code), None, f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            return 0, None, f"transport error ({type(exc).__name__})"

        if "gzip" in encoding or raw_bytes[:2] == b"\x1f\x8b":
            try:
                raw_bytes = gzip.decompress(raw_bytes)
            except OSError:
                return status, None, "gzip decode error"
        else:
            pass

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except ValueError:
            return status, None, "invalid JSON payload"
        return status, parsed, None


def resolve_smtp_password(environ: Mapping[str, str] | None = None) -> str | None:
    """Resolve SMTP password from `TB_SMTP_PASSWORD_FILE` (preferred) or `TB_SMTP_PASSWORD`."""
    env = os.environ if environ is None else environ
    pw_file_raw = str(env.get("TB_SMTP_PASSWORD_FILE") or "").strip()
    if pw_file_raw:
        pw_path = Path(pw_file_raw)
        if not pw_path.is_file():
            raise NotifierConfigError("TB_SMTP_PASSWORD_FILE does not exist")
        else:
            pass
        try:
            lines = pw_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise NotifierConfigError("Unable to read TB_SMTP_PASSWORD_FILE") from exc
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return stripped
            else:
                pass
        raise NotifierConfigError("TB_SMTP_PASSWORD_FILE is empty")
    else:
        pass

    raw_pw = str(env.get("TB_SMTP_PASSWORD") or "").strip()
    if raw_pw:
        return raw_pw
    else:
        return None


def load_smtp_config(environ: Mapping[str, str] | None = None) -> SmtpConfig:
    """Load & validate standard vendor-neutral SMTP settings from environment variables."""
    env = os.environ if environ is None else environ
    host = str(env.get("TB_SMTP_HOST") or DEFAULT_SMTP_HOST).strip()
    if not host or _HEADER_CRLF_RE.search(host):
        raise NotifierConfigError("TB_SMTP_HOST must be a valid non-empty hostname")
    else:
        pass

    port_raw = str(env.get("TB_SMTP_PORT") or DEFAULT_SMTP_PORT).strip()
    if not port_raw.isdigit():
        raise NotifierConfigError(f"TB_SMTP_PORT must be an integer (got {port_raw!r})")
    else:
        pass
    port = int(port_raw)
    if port < 1 or port > 65535:
        raise NotifierConfigError(f"TB_SMTP_PORT must be in 1..65535 (got {port})")
    else:
        pass

    sec_raw = str(env.get("TB_SMTP_SECURITY") or "auto").strip().lower()
    security: Literal["starttls", "ssl"]
    if sec_raw == "auto":
        security = "ssl" if port == 465 else "starttls"
    elif sec_raw == "ssl":
        security = "ssl"
    elif sec_raw == "starttls":
        security = "starttls"
    else:
        raise NotifierConfigError(
            f"TB_SMTP_SECURITY must be 'auto', 'starttls', or 'ssl' (got {sec_raw!r})"
        )

    username = str(env.get("TB_SMTP_USER") or "").strip()
    if not username or _HEADER_CRLF_RE.search(username):
        raise NotifierConfigError("TB_SMTP_USER is required for SMTP delivery")
    else:
        pass

    password = resolve_smtp_password(env)
    if not password:
        raise NotifierConfigError(
            "SMTP password required via TB_SMTP_PASSWORD_FILE (preferred) or TB_SMTP_PASSWORD"
        )
    else:
        pass

    sender_raw = str(env.get("TB_NOTIFY_FROM") or username).strip()
    sender = _clean_header_value(sender_raw, field_name="From")

    raw_to = str(env.get("TB_NOTIFY_TO") or "").strip()
    if not raw_to:
        raise NotifierConfigError("TB_NOTIFY_TO is required for SMTP delivery")
    else:
        pass
    recipients: list[str] = []
    for part in raw_to.split(","):
        addr = _HEADER_CRLF_RE.sub("", part).strip()
        if not addr:
            continue
        else:
            pass
        if not _EMAIL_ADDR_RE.match(addr):
            raise NotifierConfigError(f"Invalid recipient email address in TB_NOTIFY_TO: {addr!r}")
        else:
            recipients.append(addr)
    if not recipients:
        raise NotifierConfigError("TB_NOTIFY_TO must contain at least one valid email address")
    else:
        pass

    timeout_raw = str(env.get("TB_SMTP_TIMEOUT") or DEFAULT_SMTP_TIMEOUT_SECONDS).strip()
    try:
        timeout = float(timeout_raw)
    except ValueError as exc:
        raise NotifierConfigError(f"Invalid TB_SMTP_TIMEOUT: {timeout_raw!r}") from exc
    if timeout <= 0.0:
        raise NotifierConfigError("TB_SMTP_TIMEOUT must be positive")
    else:
        pass

    return SmtpConfig(
        host=host,
        port=port,
        username=username,
        password=password,
        sender=sender,
        recipients=tuple(recipients),
        security=security,
        timeout=timeout,
    )


def send_email(
    rendered: RenderedEmail,
    smtp_config: SmtpConfig,
    *,
    extra_secrets: Sequence[str] = (),
    now: datetime | None = None,
    smtp_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Validate privacy wall and deliver multipart (plain + HTML) email over STARTTLS or SSL."""
    subject = _clean_header_value(rendered.subject, field_name="Subject")
    secrets_to_guard = list(extra_secrets) + [smtp_config.password]
    validate_outgoing_privacy(
        subject=subject,
        text_body=rendered.text_body,
        html_body=rendered.html_body,
        extra_secrets=secrets_to_guard,
    )

    ts = datetime.now(UTC) if now is None else now
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _clean_header_value(smtp_config.sender, field_name="From")
    msg["To"] = ", ".join(smtp_config.recipients)
    msg["Date"] = format_datetime(ts)
    msg["X-TradingBoard-Mode"] = rendered.mode
    msg.set_content(rendered.text_body, subtype="plain", charset="utf-8")
    msg.add_alternative(rendered.html_body, subtype="html", charset="utf-8")

    ssl_ctx = ssl.create_default_context()
    try:
        if smtp_config.security == "ssl":
            client_cls = smtplib.SMTP_SSL if smtp_factory is None else smtp_factory
            with client_cls(
                smtp_config.host,
                smtp_config.port,
                timeout=smtp_config.timeout,
                context=ssl_ctx,
            ) as conn:
                conn.ehlo()
                conn.login(smtp_config.username, smtp_config.password)
                conn.send_message(msg)
        else:
            client_cls = smtplib.SMTP if smtp_factory is None else smtp_factory
            with client_cls(
                smtp_config.host,
                smtp_config.port,
                timeout=smtp_config.timeout,
            ) as conn:
                conn.ehlo()
                conn.starttls(context=ssl_ctx)
                conn.ehlo()
                conn.login(smtp_config.username, smtp_config.password)
                conn.send_message(msg)
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        raise NotifierDeliveryError(
            f"SMTP delivery failed ({smtp_config.host}:{smtp_config.port} "
            f"{smtp_config.security}): {type(exc).__name__}"
        ) from exc

    return {
        "sent": True,
        "host": smtp_config.host,
        "port": smtp_config.port,
        "security": smtp_config.security,
        "recipient_count": len(smtp_config.recipients),
        "subject": subject,
    }


def _as_dict(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    else:
        return {}


def _as_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    else:
        return []


def _parse_json_maybe(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    elif isinstance(val, str) and val.strip():
        try:
            loaded = json.loads(val)
        except ValueError:
            return {}
        if isinstance(loaded, dict):
            return loaded
        else:
            return {}
    else:
        return {}


def _fmt_num(val: Any, *, digits: int = 2, suffix: str = "", signed: bool = False) -> str:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return "缺失"
    else:
        pass
    fval = float(val)
    if signed:
        return f"{fval:+.{digits}f}{suffix}"
    else:
        return f"{fval:.{digits}f}{suffix}"


def _extract_collateral_state(
    radar: dict[str, Any], market: dict[str, Any]
) -> dict[str, Any] | None:
    """Locate v8 Collateral 3-State Machine payload across Market/Radar response locations."""
    candidates = (
        market.get("collateral_state"),
        _as_dict(market.get("macro_dimensions")).get("collateral_state"),
        radar.get("collateral_state"),
        _as_dict(radar.get("market_summary")).get("collateral_state"),
    )
    for cand in candidates:
        if isinstance(cand, dict) and cand.get("state_code"):
            return cand
        else:
            pass
    return None


def _extract_vol_term_gate(radar: dict[str, Any], market: dict[str, Any]) -> dict[str, Any] | None:
    """Locate v8 `vol_term` 2-day hysteresis gate payload across Market/Radar responses."""
    candidates = (
        market.get("vol_term"),
        market.get("vol_term_hysteresis"),
        _as_dict(market.get("macro_dimensions")).get("vol_term"),
        _as_dict(market.get("macro_dimensions")).get("vol_term_hysteresis"),
        radar.get("vol_term"),
        radar.get("vol_term_hysteresis"),
        _as_dict(radar.get("market_summary")).get("vol_term"),
    )
    for cand in candidates:
        if isinstance(cand, dict) and (
            cand.get("term_state") is not None
            or cand.get("streak_label") is not None
            or cand.get("ratio") is not None
        ):
            return cand
        else:
            pass

    # Graceful fallback to v7 FourPillars `vol_tail` pillar summary if v8 gate is absent.
    vol_tail = _as_dict(_as_dict(market.get("four_pillars")).get("vol_tail"))
    if vol_tail:
        ratio_val: float | None = None
        for metric in _as_list(vol_tail.get("metrics")):
            m = _as_dict(metric)
            mkey = str(m.get("key") or "").lower()
            if "vix3m" in mkey or "term" in mkey:
                raw_v = m.get("value")
                if isinstance(raw_v, (int, float)) and not isinstance(raw_v, bool):
                    ratio_val = float(raw_v)
                    break
                else:
                    pass
            else:
                pass
        return {
            "term_state": str(vol_tail.get("state") or "unknown"),
            "ratio": ratio_val,
            "throttle_active": str(vol_tail.get("state") or "") == "high",
            "streak_label": None,
            "summary_zh": _clean_text(vol_tail.get("summary") or vol_tail.get("state_label")),
        }
    else:
        return None


def _extract_pending_dossiers(raw_pending: Any) -> list[dict[str, Any]]:
    items_raw: list[Any]
    if isinstance(raw_pending, list):
        items_raw = raw_pending
    elif isinstance(raw_pending, dict):
        cand = raw_pending.get("items")
        if not isinstance(cand, list):
            cand = raw_pending.get("dossiers")
        else:
            pass
        items_raw = cand if isinstance(cand, list) else []
    else:
        items_raw = []

    out: list[dict[str, Any]] = []
    for item in items_raw:
        row = _as_dict(item)
        sym = _clean_text(row.get("symbol"), max_len=24).upper()
        if not sym:
            continue
        else:
            pass
        delta = _parse_json_maybe(row.get("delta_summary") or row.get("delta_summary_json"))
        critic = _parse_json_maybe(row.get("critic") or row.get("critic_json"))
        out.append(
            {
                "symbol": sym,
                "version": row.get("version"),
                "status": _clean_text(row.get("status") or "pending_review", max_len=32),
                "title": _clean_text(row.get("title"), max_len=140),
                "trigger_reason": _clean_text(row.get("trigger_reason"), max_len=160),
                "research_as_of": _clean_text(row.get("research_as_of"), max_len=32) or None,
                "content_sha256": _clean_text(row.get("content_sha256"), max_len=64),
                "bear_target": row.get("bear_target"),
                "base_target": row.get("base_target"),
                "bull_target": row.get("bull_target"),
                "base_upside_pct": row.get("base_upside_pct"),
                "delta_verdict": _clean_text(delta.get("verdict"), max_len=32),
                "delta_summary": _clean_text(
                    delta.get("summary") or delta.get("reason"), max_len=200
                ),
                "critic_verdict": _clean_text(critic.get("verdict"), max_len=32),
                "critic_memo": _clean_text(
                    critic.get("memo") or critic.get("summary"), max_len=200
                ),
            }
        )
    return out


def _extract_fired_triggers(
    radar: dict[str, Any], raw_triggers: Any
) -> tuple[list[dict[str, Any]], int]:
    """Combine fired `watchlist_alerts` from Radar with fired `/api/watchlist/triggers` items."""
    fired: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    for raw_alert in _as_list(radar.get("watchlist_alerts")):
        alert = _as_dict(raw_alert)
        kind = str(alert.get("kind") or "")
        if kind != "trigger_hit":
            continue
        else:
            pass
        sym = _clean_text(alert.get("symbol"), max_len=24).upper()
        title = _clean_text(alert.get("title"), max_len=160)
        detail = _clean_text(alert.get("detail"), max_len=240)
        if not sym or not title:
            continue
        else:
            pass
        dedup_key = (sym, title)
        if dedup_key in seen_keys:
            continue
        else:
            seen_keys.add(dedup_key)
        fired.append(
            {
                "symbol": sym,
                "list_bucket": _clean_text(alert.get("list_bucket") or "watch", max_len=24),
                "severity": _clean_text(alert.get("severity") or "high", max_len=16),
                "title": title,
                "detail": detail,
                "metric_value": alert.get("metric_value"),
                "as_of": _clean_text(alert.get("as_of"), max_len=32) or None,
            }
        )

    trigger_items: list[Any]
    if isinstance(raw_triggers, list):
        trigger_items = raw_triggers
    elif isinstance(raw_triggers, dict):
        trigger_items = _as_list(raw_triggers.get("items"))
    else:
        trigger_items = []

    armed_count = 0
    for raw_t in trigger_items:
        t = _as_dict(raw_t)
        if t.get("active", True):
            armed_count += 1
        else:
            pass
        is_fired = bool(t.get("fired")) or str(t.get("state") or "").lower() == "fired"
        if not is_fired:
            continue
        else:
            pass
        sym = _clean_text(t.get("symbol"), max_len=24).upper()
        metric = _clean_text(t.get("metric"), max_len=32)
        op = _clean_text(t.get("op"), max_len=8)
        val = t.get("value")
        title = f"{sym} {metric} {op} {val}".strip()
        dedup_key = (sym, title)
        if not sym or dedup_key in seen_keys:
            continue
        else:
            seen_keys.add(dedup_key)
        fired.append(
            {
                "symbol": sym,
                "list_bucket": "watch",
                "severity": "high",
                "title": title,
                "detail": _clean_text(t.get("note") or title, max_len=240),
                "metric_value": t.get("observed") if t.get("observed") is not None else val,
                "as_of": _clean_text(t.get("updated_at"), max_len=32) or None,
            }
        )

    return fired, armed_count


def _extract_active_risk_warnings(radar: dict[str, Any], market: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    verdict = _as_dict(radar.get("daily_verdict"))
    banner = _as_dict(verdict.get("warning_banner"))
    if banner.get("title"):
        b_title = _clean_text(banner.get("title"), max_len=140)
        b_detail = _clean_text(banner.get("detail"), max_len=220)
        warnings.append(f"{b_title}：{b_detail}" if b_detail else b_title)
    else:
        pass

    seen_ev: set[str] = set()
    raw_warning_events = _as_list(radar.get("warning_events")) + _as_list(
        radar.get("active_events")
    )
    for item in raw_warning_events:
        row = _as_dict(item)
        kind = str(row.get("pattern_kind") or "")
        if (
            kind
            and kind not in ("risk_warning", "warning")
            and item not in _as_list(radar.get("warning_events"))
        ):
            continue
        else:
            pass
        ev = _as_dict(row.get("event")) if isinstance(row.get("event"), dict) else row
        key = _clean_text(ev.get("key") or ev.get("name"), max_len=64)
        name = _clean_text(ev.get("name") or key, max_len=140)
        if not name or key in seen_ev:
            continue
        else:
            seen_ev.add(key)
        warnings.append(f"风险预警事件：{name}")

    for raw_prompt in _as_list(market.get("event_prompts"))[:5]:
        pr = _as_dict(raw_prompt)
        label = _clean_text(pr.get("name") or pr.get("title") or pr.get("label"), max_len=140)
        if label and label not in seen_ev:
            seen_ev.add(label)
            warnings.append(f"宏观提示：{label}")
        else:
            pass

    return warnings


def _render_markdown_to_safe_html(md_text: str) -> str:
    """Convert simple Markdown lines into clean, strictly HTML-escaped email markup."""
    lines = md_text.splitlines()
    blocks: list[str] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        else:
            pass
        escaped = html.escape(line)
        if line.startswith("### "):
            blocks.append(
                f'<h4 style="margin:12px 0 4px 0;font-size:14px;color:#0F172A;">'
                f"{html.escape(line[4:].strip())}</h4>"
            )
        elif line.startswith("## "):
            blocks.append(
                f'<h3 style="margin:14px 0 6px 0;font-size:15px;color:#0F172A;">'
                f"{html.escape(line[3:].strip())}</h3>"
            )
        elif line.startswith("# "):
            blocks.append(
                f'<h3 style="margin:14px 0 6px 0;font-size:16px;color:#0F172A;">'
                f"{html.escape(line[2:].strip())}</h3>"
            )
        elif line.startswith("- ") or line.startswith("* "):
            blocks.append(
                f'<div style="margin:3px 0 3px 12px;font-size:13px;line-height:1.55;'
                f'color:#1E293B;">• {html.escape(line[2:].strip())}</div>'
            )
        else:
            blocks.append(
                f'<p style="margin:5px 0;font-size:13px;line-height:1.6;color:#1E293B;">'
                f"{escaped}</p>"
            )
    return "\n".join(blocks)


def _fetch_core_snapshot(
    core_client: _ReadOnlyJsonClient,
    *,
    sidecar_client: _ReadOnlyJsonClient | None = None,
    include_morning_brief: bool = False,
) -> dict[str, Any]:
    """Fetch Core endpoints (+ optional Sidecar brief) with graceful 404/offline handling."""
    fetch_warnings: list[str] = []

    st_radar, radar_raw, err_radar = core_client.get_json("/api/screens/radar")
    radar = _as_dict(radar_raw)
    if err_radar is not None:
        fetch_warnings.append(f"/api/screens/radar unavailable ({err_radar})")
    else:
        pass

    st_market, market_raw, err_market = core_client.get_json("/api/screens/market")
    market = _as_dict(market_raw)
    if err_market is not None:
        fetch_warnings.append(f"/api/screens/market unavailable ({err_market})")
    else:
        pass

    st_pending, pending_raw, err_pending = core_client.get_json("/api/valuation/dossiers/pending")
    if st_pending == 404:
        pending_dossiers: list[dict[str, Any]] = []
    elif err_pending is not None:
        pending_dossiers = []
        fetch_warnings.append(f"/api/valuation/dossiers/pending unavailable ({err_pending})")
    else:
        pending_dossiers = _extract_pending_dossiers(pending_raw)

    st_trig, trig_raw, err_trig = core_client.get_json("/api/watchlist/triggers")
    if st_trig == 404:
        triggers_raw: Any = {"items": []}
    elif err_trig is not None:
        triggers_raw = {"items": []}
        fetch_warnings.append(f"/api/watchlist/triggers unavailable ({err_trig})")
    else:
        triggers_raw = trig_raw

    morning_brief: dict[str, Any] | None = None
    morning_brief_note = "未请求 Sidecar DeepSeek 晨报"
    if include_morning_brief and sidecar_client is not None:
        st_brief, brief_raw, err_brief = sidecar_client.get_json("/ai/morning-brief")
        if err_brief is None and isinstance(brief_raw, dict) and brief_raw.get("brief_md"):
            morning_brief = brief_raw
            morning_brief_note = "ok"
        else:
            reason = err_brief or f"HTTP {st_brief}"
            morning_brief_note = f"DeepSeek 侧车暂未就绪（{reason}），已回退为纯确定性事实晨报"
    else:
        pass

    return {
        "radar": radar,
        "market": market,
        "pending_dossiers": pending_dossiers,
        "triggers_raw": triggers_raw,
        "morning_brief": morning_brief,
        "morning_brief_note": morning_brief_note,
        "fetch_warnings": fetch_warnings,
        "http_statuses": {
            "radar": st_radar,
            "market": st_market,
            "pending_dossiers": st_pending,
            "triggers": st_trig,
        },
    }


def render_morning_digest(
    snapshot: Mapping[str, Any],
    *,
    dashboard_url: str | None = None,
) -> RenderedEmail:
    """Render high-signal HTML + plain-text Chinese Daily War-Room Morning Digest."""
    radar = _as_dict(snapshot.get("radar"))
    market = _as_dict(snapshot.get("market"))
    pending_dossiers = list(snapshot.get("pending_dossiers") or [])
    triggers_raw = snapshot.get("triggers_raw")
    morning_brief = _as_dict(snapshot.get("morning_brief"))
    brief_note = _clean_text(snapshot.get("morning_brief_note"), max_len=160)
    fetch_warnings = list(snapshot.get("fetch_warnings") or [])

    as_of = (
        _clean_text(radar.get("as_of"), max_len=32)
        or _clean_text(market.get("as_of"), max_len=32)
        or _clean_text(morning_brief.get("as_of"), max_len=32)
        or "缺失"
    )

    verdict = _as_dict(radar.get("daily_verdict"))
    market_summary = _as_dict(radar.get("market_summary"))
    mkt_conclusion = _as_dict(_as_dict(market.get("summary")).get("conclusion"))
    mkt_env = _as_dict(_as_dict(market.get("today")).get("environment"))

    posture_label = (
        _clean_text(verdict.get("posture_label"), max_len=80)
        or _clean_text(mkt_conclusion.get("name"), max_len=80)
        or _clean_text(mkt_env.get("conclusion"), max_len=80)
        or "数据暂缺"
    )
    headline = (
        _clean_text(verdict.get("headline"), max_len=240)
        or _clean_text(mkt_conclusion.get("note"), max_len=240)
        or "暂无宏观判词"
    )
    drivers = [_clean_text(d, max_len=180) for d in _as_list(verdict.get("drivers"))[:5] if d]
    stress_score = verdict.get("stress_score")
    combined_exp = (
        verdict.get("combined_exposure_pct")
        if verdict.get("combined_exposure_pct") is not None
        else radar.get("combined_exposure_pct")
    )

    collateral = _extract_collateral_state(radar, market)
    collateral_code = (
        _clean_text(collateral.get("state_code"), max_len=40) if collateral else "unknown"
    )
    default_col_label, col_color, _col_tone = _STATE_BADGE_MAP.get(
        collateral_code, _STATE_BADGE_MAP["unknown"]
    )
    collateral_label = (
        _clean_text(collateral.get("label_zh"), max_len=80) if collateral else ""
    ) or default_col_label
    collateral_summary = (
        _clean_text(collateral.get("summary_zh"), max_len=240) if collateral else ""
    ) or "当前核心接口尚未返回三态抵押品读数（待接入或缺失）。"
    cash_signals = (
        [_clean_text(s, max_len=120) for s in _as_list(collateral.get("cashification_signals"))]
        if collateral
        else []
    )

    vol_gate = _extract_vol_term_gate(radar, market)
    if vol_gate is not None:
        vt_state = _clean_text(vol_gate.get("term_state") or "unknown", max_len=32)
        vt_ratio = _fmt_num(vol_gate.get("ratio"), digits=3)
        vt_streak = _clean_text(vol_gate.get("streak_label"), max_len=16) or "缺失"
        vt_throttle = bool(vol_gate.get("throttle_active"))
        vt_throttle_zh = "节流开启（防倒挂）" if vt_throttle else "门控放行"
        vt_summary = _clean_text(vol_gate.get("summary_zh"), max_len=220) or (
            f"状态 {vt_state} · VIX/VIX3M={vt_ratio} · 连续贴水计数 {vt_streak} · {vt_throttle_zh}"
        )
    else:
        vt_state = "missing"
        vt_ratio = "缺失"
        vt_streak = "缺失"
        vt_throttle = False
        vt_throttle_zh = "数据暂缺"
        vt_summary = "波动率期限结构门控暂缺。"

    risk_warnings = _extract_active_risk_warnings(radar, market)
    fired_triggers, armed_trigger_count = _extract_fired_triggers(radar, triggers_raw)

    pillars_raw = _as_list(market_summary.get("pillars")) or _as_list(
        _as_dict(market.get("four_pillars")).get("pillars")
    )
    pillar_lines: list[str] = []
    for p_raw in pillars_raw[:4]:
        p = _as_dict(p_raw)
        p_title = _clean_text(p.get("title") or p.get("key"), max_len=40)
        p_state = _clean_text(p.get("state_label") or p.get("state"), max_len=24)
        p_sum = _clean_text(p.get("summary"), max_len=140)
        if p_title:
            line = f"{p_title} [{p_state}]：{p_sum}" if p_sum else f"{p_title} [{p_state}]"
            pillar_lines.append(line)
        else:
            pass

    state2_tag = " [STATE-2 警报]" if collateral_code == "state_2_centripetal" else ""
    counts_parts: list[str] = []
    if fired_triggers:
        counts_parts.append(f"触发 {len(fired_triggers)}")
    else:
        pass
    if pending_dossiers:
        counts_parts.append(f"待审重估 {len(pending_dossiers)}")
    else:
        pass
    counts_tag = f" ({' · '.join(counts_parts)})" if counts_parts else ""
    subject = _clean_header_value(
        f"[TradingBoard 盘前战情晨报] {as_of} · {posture_label}{state2_tag}{counts_tag}",
        field_name="Subject",
    )

    # --- Plain-text rendering ---
    stress_txt = _fmt_num(stress_score, digits=0)
    exp_txt = _fmt_num(combined_exp, digits=1, suffix="%")
    txt: list[str] = [
        f"TradingBoard 盘前战情晨报 | 数据日期: {as_of}",
        "=" * 56,
        "",
        "【1. 宏观态势与四柱读数】",
        f"- 当前姿态: {posture_label}",
        f"- 核心判词: {headline}",
        f"- 综合压力分: {stress_txt} | 组合目标敞口: {exp_txt}",
    ]
    for drv in drivers:
        txt.append(f"  · 驱动: {drv}")
    for pl in pillar_lines:
        txt.append(f"  · {pl}")

    txt.extend(
        [
            "",
            "【2. 抵押品三态（State 1/2/3）与 vol_term 迟滞门控】",
            f"- 抵押品状态: {collateral_label} ({collateral_code})",
            f"- 解读: {collateral_summary}",
        ]
    )
    if cash_signals:
        txt.append(f"- 现金化信号: {'；'.join(cash_signals)}")
    else:
        pass
    txt.extend(
        [
            f"- vol_term 门控: {vt_throttle_zh} "
            f"(state={vt_state}, ratio={vt_ratio}, streak={vt_streak})",
            f"- 门控说明: {vt_summary}",
            "",
            f"【3. 活跃风险预警 ({len(risk_warnings)})】",
        ]
    )
    if risk_warnings:
        for rw in risk_warnings:
            txt.append(f"- {rw}")
    else:
        txt.append("- 当前无活跃风险预警事件。")

    txt.extend(
        [
            "",
            f"【4. 观察池已触发规则 ({len(fired_triggers)} 触发 / {armed_trigger_count} 启用)】",
        ]
    )
    if fired_triggers:
        for ft in fired_triggers:
            txt.append(f"- [{ft['symbol']}] ({ft['list_bucket']}) {ft['title']} — {ft['detail']}")
    else:
        txt.append("- 暂无新触发的观察池价格/估值/技术告警。")

    txt.extend(
        [
            "",
            f"【5. AI 待审个股重估队列 ({len(pending_dossiers)})】",
        ]
    )
    if pending_dossiers:
        for pd in pending_dossiers:
            upside_txt = _fmt_num(pd["base_upside_pct"], digits=1, suffix="%", signed=True)
            rng = (
                f"Bear {_fmt_num(pd['bear_target'])} / "
                f"Base {_fmt_num(pd['base_target'])} ({upside_txt}) / "
                f"Bull {_fmt_num(pd['bull_target'])}"
            )
            ver_tag = f"v{pd['version']}" if pd["version"] is not None else "draft"
            txt.append(f"- [{pd['symbol']} {ver_tag}] {pd['title'] or '增量重估草稿'} | {rng}")
            if pd["trigger_reason"]:
                txt.append(f"  · 触发原因: {pd['trigger_reason']}")
            else:
                pass
            if pd["delta_verdict"] or pd["delta_summary"]:
                dv = pd["delta_verdict"] or "未标注"
                ds = pd["delta_summary"] or "无摘要"
                txt.append(f"  · 增量裁决: {dv} — {ds}")
            else:
                pass
            if pd["critic_verdict"] or pd["critic_memo"]:
                cv = pd["critic_verdict"] or "未标注"
                cm = pd["critic_memo"] or "无备注"
                txt.append(f"  · Critic 二审: {cv} — {cm}")
            else:
                pass
    else:
        txt.append("- 当前无待审 AI 研报或增量重估草稿。")

    txt.extend(["", "【6. DeepSeek 侧车盘前综合简报】"])
    brief_md = str(morning_brief.get("brief_md") or "").strip()
    if brief_md:
        brief_model = _clean_text(morning_brief.get("model") or "deepseek", max_len=48)
        brief_cite = _clean_text(morning_brief.get("citation"), max_len=64)
        txt.append(f"- 模型: {brief_model} {brief_cite}".strip())
        txt.append("")
        txt.append(brief_md)
    else:
        txt.append(f"- {brief_note or 'DeepSeek 侧车暂未配置或离线，已仅展示确定性事实。'}")

    if fetch_warnings:
        txt.extend(["", "【数据完整性提示】"])
        for fw in fetch_warnings:
            txt.append(f"- {fw}")
    else:
        pass

    if dashboard_url:
        txt.extend(["", f"看板直达: {dashboard_url}/radar"])
    else:
        pass
    txt.append("")
    txt.append(
        "声明: 本邮件仅含脱敏公开市场与观察池事实，零个人隐私与交易指令（oos_accessed=false）。"
    )
    text_body = "\n".join(txt) + "\n"

    # --- HTML rendering (inline CSS, Gmail/Apple Mail safe, 100% html.escape) ---
    drivers_html = "".join(
        f'<li style="margin:3px 0;color:#334155;">{html.escape(d)}</li>' for d in drivers
    )
    pillars_html = "".join(
        f'<li style="margin:3px 0;color:#334155;">{html.escape(pl)}</li>' for pl in pillar_lines
    )
    warnings_html = (
        '<ul style="margin:0 0 0 18px;padding:0;font-size:13px;">'
        + "".join(
            f'<li style="margin:4px 0;color:#9F1239;">{html.escape(rw)}</li>'
            for rw in risk_warnings
        )
        + "</ul>"
        if risk_warnings
        else '<p style="margin:4px 0;font-size:13px;color:#64748B;">当前无活跃风险预警事件。</p>'
    )
    triggers_html = (
        '<ul style="margin:0 0 0 18px;padding:0;font-size:13px;">'
        + "".join(
            f'<li style="margin:5px 0;color:#0F172A;">'
            f"<strong>{html.escape(ft['symbol'])}</strong> "
            f'<span style="color:#64748B;">({html.escape(ft["list_bucket"])})</span> — '
            f"{html.escape(ft['title'])}"
            f'<div style="font-size:12px;color:#475569;margin-top:2px;">'
            f"{html.escape(ft['detail'])}</div>"
            f"</li>"
            for ft in fired_triggers
        )
        + "</ul>"
        if fired_triggers
        else (
            '<p style="margin:4px 0;font-size:13px;color:#64748B;">暂无新触发的观察池告警规则。</p>'
        )
    )

    pending_cards: list[str] = []
    for pd in pending_dossiers:
        ver_tag = f"v{pd['version']}" if pd["version"] is not None else "draft"
        upside_html_txt = _fmt_num(pd["base_upside_pct"], digits=1, suffix="%", signed=True)
        rng_text = (
            f"Bear {_fmt_num(pd['bear_target'])} · "
            f"Base {_fmt_num(pd['base_target'])} ({upside_html_txt}) · "
            f"Bull {_fmt_num(pd['bull_target'])}"
        )
        extra_bits: list[str] = []
        if pd["trigger_reason"]:
            extra_bits.append(f"触发：{pd['trigger_reason']}")
        else:
            pass
        if pd["delta_verdict"] or pd["delta_summary"]:
            extra_bits.append(
                f"增量：{pd['delta_verdict'] or '未标注'} — {pd['delta_summary'] or '无摘要'}"
            )
        else:
            pass
        if pd["critic_verdict"] or pd["critic_memo"]:
            extra_bits.append(
                f"Critic：{pd['critic_verdict'] or '未标注'} — {pd['critic_memo'] or '无备注'}"
            )
        else:
            pass
        extra_html = "".join(
            f'<div style="font-size:12px;color:#475569;margin-top:2px;">{html.escape(b)}</div>'
            for b in extra_bits
        )
        pending_cards.append(
            '<div style="border-left:3px solid #6366F1;padding:6px 10px;margin:8px 0;'
            'background:#F8FAFC;border-radius:4px;">'
            f'<div style="font-size:13px;font-weight:600;color:#0F172A;">'
            f"{html.escape(pd['symbol'])} {html.escape(ver_tag)} · "
            f"{html.escape(pd['title'] or '增量重估草稿')}</div>"
            f'<div style="font-size:12px;color:#334155;margin-top:2px;">'
            f"{html.escape(rng_text)}</div>"
            f"{extra_html}</div>"
        )
    pending_html = (
        "".join(pending_cards)
        if pending_cards
        else '<p style="margin:4px 0;color:#64748B;">当前无待审 AI 研报或增量重估草稿。</p>'
    )

    if brief_md:
        brief_meta = (
            f"{_clean_text(morning_brief.get('model') or 'deepseek', max_len=48)} "
            f"{_clean_text(morning_brief.get('citation'), max_len=64)}"
        ).strip()
        brief_html = (
            f'<div style="font-size:12px;color:#64748B;margin-bottom:8px;">'
            f"{html.escape(brief_meta)}</div>"
            f"{_render_markdown_to_safe_html(brief_md)}"
        )
    else:
        brief_html = (
            f'<p style="margin:4px 0;color:#64748B;">'
            f"{html.escape(brief_note or 'DeepSeek 侧车暂未配置或离线，已仅展示确定性事实。')}</p>"
        )

    cta_html = ""
    if dashboard_url:
        radar_link = html.escape(f"{dashboard_url}/radar", quote=True)
        cta_html = (
            '<div style="margin-top:18px;text-align:center;">'
            f'<a href="{radar_link}" style="display:inline-block;padding:9px 18px;'
            "background:#0F172A;color:#F8FAFC;text-decoration:none;border-radius:6px;"
            'font-size:13px;font-weight:600;">打开 TradingBoard 实战雷达 →</a></div>'
        )
    else:
        pass

    vt_badge_color = "#F43F5E" if vt_throttle else "#10B981"
    cash_html = (
        f'<div style="font-size:12px;color:#9F1239;margin-top:4px;">'
        f"现金化信号：{html.escape('；'.join(cash_signals))}</div>"
        if cash_signals
        else ""
    )

    html_body = (
        '<!doctype html><html lang="zh-CN"><body style="margin:0;padding:16px;'
        'background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;">'
        '<div style="max-width:680px;margin:0 auto;background:#FFFFFF;border-radius:10px;'
        'overflow:hidden;border:1px solid #E2E8F0;">'
        '<div style="background:#03050F;color:#EEF2FF;padding:20px 24px;">'
        '<div style="font-size:11px;letter-spacing:0.08em;color:#94A3B8;text-transform:uppercase;">'
        "TRADINGBOARD WAR-ROOM MORNING DIGEST</div>"
        '<div style="font-size:20px;font-weight:700;margin-top:6px;">'
        f"{html.escape(posture_label)}</div>"
        '<div style="font-size:13px;color:#CBD5E1;margin-top:4px;">'
        f"数据日期：{html.escape(as_of)} · 综合压力分：{stress_txt} · "
        f"组合敞口：{exp_txt}</div>"
        "</div>"
        '<div style="padding:20px 24px;">'
        '<div style="padding:12px 14px;background:#F8FAFC;border:1px solid #E2E8F0;'
        'border-radius:8px;margin-bottom:16px;">'
        f'<div style="font-size:14px;font-weight:600;color:#0F172A;">{html.escape(headline)}</div>'
        '<ul style="margin:8px 0 0 18px;padding:0;font-size:13px;">'
        f"{drivers_html}{pillars_html}</ul>"
        "</div>"
        '<div style="padding:12px 14px;border:1px solid #E2E8F0;'
        'border-radius:8px;margin-bottom:16px;">'
        '<div style="font-size:13px;font-weight:700;color:#0F172A;margin-bottom:8px;">'
        "抵押品三态（State 1/2/3）与 vol_term 迟滞门控</div>"
        '<div style="margin-bottom:6px;">'
        '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;'
        f'font-weight:600;color:#FFFFFF;background:{col_color};">'
        f"{html.escape(collateral_label)}</span> "
        '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;'
        f'font-weight:600;color:#FFFFFF;background:{vt_badge_color};">'
        f"vol_term: {html.escape(vt_throttle_zh)} ({html.escape(vt_streak)})</span>"
        "</div>"
        '<div style="font-size:13px;color:#334155;line-height:1.5;">'
        f"{html.escape(collateral_summary)}</div>"
        f"{cash_html}"
        '<div style="font-size:12px;color:#475569;margin-top:6px;">'
        f"VIX/VIX3M = {html.escape(vt_ratio)} · {html.escape(vt_summary)}</div>"
        "</div>"
        '<div style="margin-bottom:16px;">'
        '<h3 style="margin:0 0 6px 0;font-size:14px;color:#0F172A;">'
        f"活跃风险预警 ({len(risk_warnings)})</h3>"
        f"{warnings_html}"
        "</div>"
        '<div style="margin-bottom:16px;">'
        '<h3 style="margin:0 0 6px 0;font-size:14px;color:#0F172A;">'
        f"已触发观察池规则 ({len(fired_triggers)} / {armed_trigger_count} 启用)</h3>"
        f"{triggers_html}"
        "</div>"
        '<div style="margin-bottom:16px;">'
        '<h3 style="margin:0 0 6px 0;font-size:14px;color:#0F172A;">'
        f"AI 待审重估队列 ({len(pending_dossiers)})</h3>"
        f"{pending_html}"
        "</div>"
        '<div style="padding:14px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;">'
        '<h3 style="margin:0 0 6px 0;font-size:14px;color:#0F172A;">DeepSeek 侧车执行简报</h3>'
        f"{brief_html}"
        "</div>"
        f"{cta_html}"
        '<div style="margin-top:18px;padding-top:12px;border-top:1px solid #E2E8F0;'
        'font-size:11px;color:#94A3B8;">'
        "本邮件由 TradingBoard 隔离侧车自动生成，零个人隐私与交易指令（oos_accessed=false）。"
        "</div>"
        "</div></div></body></html>"
    )

    return RenderedEmail(
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        as_of=None if as_of == "缺失" else as_of,
        mode="morning",
        metadata={
            "posture_label": posture_label,
            "collateral_state": collateral_code,
            "vol_term_state": vt_state,
            "vol_term_streak": vt_streak,
            "risk_warning_count": len(risk_warnings),
            "fired_trigger_count": len(fired_triggers),
            "pending_dossier_count": len(pending_dossiers),
            "deepseek_brief_included": bool(brief_md),
            "fetch_warnings": fetch_warnings,
        },
    )


def _alert_fingerprint(*parts: str) -> str:
    joined = "|".join(p.strip() for p in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def detect_alerts(snapshot: Mapping[str, Any]) -> list[AlertItem]:
    """Detect real-time alerts: State 2 liquidation, fired triggers, and new pending dossiers."""
    radar = _as_dict(snapshot.get("radar"))
    market = _as_dict(snapshot.get("market"))
    pending_dossiers = list(snapshot.get("pending_dossiers") or [])
    triggers_raw = snapshot.get("triggers_raw")

    as_of = (
        _clean_text(radar.get("as_of"), max_len=32)
        or _clean_text(market.get("as_of"), max_len=32)
        or None
    )

    alerts: list[AlertItem] = []

    # 1. State 2 centripetal liquidation alert.
    collateral = _extract_collateral_state(radar, market)
    if collateral is not None and str(collateral.get("state_code") or "") == "state_2_centripetal":
        label = _clean_text(collateral.get("label_zh"), max_len=80) or "State 2 · 向心去杠杆警报"
        summary = _clean_text(collateral.get("summary_zh"), max_len=240) or (
            "检测到美元与美债收益率齐升而股金同跌 / 跨资产正相关向心去杠杆压力。"
        )
        signals = [
            _clean_text(s, max_len=100) for s in _as_list(collateral.get("cashification_signals"))
        ]
        detail = f"{summary}（现金化信号：{'；'.join(signals)}）" if signals else summary
        alerts.append(
            AlertItem(
                fingerprint=_alert_fingerprint("state_2_centripetal", "state_2_centripetal"),
                kind="state_2_centripetal",
                severity="critical",
                title=f"宏观警报：{label}",
                detail=detail,
                symbol=None,
                as_of=as_of,
            )
        )
    else:
        pass

    # 2. Fired watchlist triggers.
    fired_triggers, _armed = _extract_fired_triggers(radar, triggers_raw)
    for ft in fired_triggers:
        sym = str(ft["symbol"])
        title = str(ft["title"])
        detail = str(ft["detail"])
        alerts.append(
            AlertItem(
                fingerprint=_alert_fingerprint("watchlist_trigger", sym, title),
                kind="watchlist_trigger",
                severity="high",
                title=f"观察池触发 [{sym}]：{title}",
                detail=detail,
                symbol=sym,
                as_of=ft.get("as_of") or as_of,
            )
        )

    # 3. New pending_review dossiers.
    for pd in pending_dossiers:
        sym = str(pd["symbol"])
        ver = str(pd["version"] if pd["version"] is not None else "draft")
        content_sig = str(pd.get("content_sha256") or pd.get("trigger_reason") or pd.get("title"))
        rng = (
            f"Bear {_fmt_num(pd['bear_target'])} / "
            f"Base {_fmt_num(pd['base_target'])} / "
            f"Bull {_fmt_num(pd['bull_target'])}"
        )
        reason = pd["trigger_reason"] or pd["delta_summary"] or "AI 增量重估已入待审队列"
        alerts.append(
            AlertItem(
                fingerprint=_alert_fingerprint("pending_dossier", sym, ver, content_sig),
                kind="pending_dossier",
                severity="medium",
                title=f"待审重估 [{sym} v{ver}]：{pd['title'] or '增量研报'}",
                detail=f"{reason} | 估值区间: {rng}",
                symbol=sym,
                as_of=pd.get("research_as_of") or as_of,
            )
        )

    return alerts


def load_notifier_state(state_file: Path) -> dict[str, dict[str, Any]]:
    """Load persisted alert dedup state (`{fingerprint: {kind, summary, sent_at}}`)."""
    if not state_file.is_file():
        return {}
    else:
        pass
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    else:
        pass
    sent = raw.get("sent_alerts")
    if not isinstance(sent, dict):
        return {}
    else:
        pass
    clean: dict[str, dict[str, Any]] = {}
    for fp, meta in sent.items():
        if isinstance(fp, str) and isinstance(meta, dict):
            clean[fp] = dict(meta)
        else:
            pass
    return clean


def save_notifier_state(state_file: Path, sent_alerts: Mapping[str, Mapping[str, Any]]) -> None:
    """Atomically persist deduplication state with `chmod 600`."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "tb.notifier_state/1",
        "sent_alerts": {k: dict(v) for k, v in sorted(sent_alerts.items())},
    }
    tmp_path = state_file.with_suffix(f".json.tmp.{os.getpid()}")
    encoded = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        else:
            pass
        raise
    os.replace(tmp_path, state_file)


def prune_expired_state(
    sent_alerts: Mapping[str, Mapping[str, Any]],
    *,
    now: datetime,
    dedup_hours: float = DEFAULT_DEDUP_HOURS,
) -> dict[str, dict[str, Any]]:
    """Keep only alert fingerprints whose `sent_at` is within `dedup_hours` of `now`."""
    cutoff = now - timedelta(hours=max(0.0, float(dedup_hours)))
    active: dict[str, dict[str, Any]] = {}
    for fp, meta in sent_alerts.items():
        sent_at_raw = str(meta.get("sent_at") or "").strip()
        if not sent_at_raw:
            continue
        else:
            pass
        try:
            parsed = datetime.fromisoformat(sent_at_raw)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        else:
            pass
        if parsed >= cutoff:
            active[fp] = dict(meta)
        else:
            pass
    return active


def render_alerts_email(
    alerts: Sequence[AlertItem],
    *,
    as_of: str | None = None,
    dashboard_url: str | None = None,
) -> RenderedEmail:
    """Render concise high-urgency Chinese HTML + plain-text real-time alert email."""
    has_state2 = any(a.kind == "state_2_centripetal" for a in alerts)
    urgent_tag = "[STATE-2 紧急警报]" if has_state2 else "[实时告警]"
    day_label = as_of or "实时"
    subject = _clean_header_value(
        f"[TradingBoard {urgent_tag}] {day_label} · {len(alerts)} 条新触发事件",
        field_name="Subject",
    )

    txt = [
        f"TradingBoard 实时战情告警 | 数据日期: {day_label}",
        "=" * 54,
        "",
    ]
    for idx, item in enumerate(alerts, start=1):
        txt.append(f"{idx}. [{item.severity.upper()}] {item.title}")
        txt.append(f"   {item.detail}")
    if dashboard_url:
        txt.extend(["", f"看板直达: {dashboard_url}/radar"])
    else:
        pass
    txt.append("")
    txt.append("声明: 本告警仅含脱敏市场与观察池事实，零个人隐私与交易指令（oos_accessed=false）。")
    text_body = "\n".join(txt) + "\n"

    sev_colors = {"critical": "#F43F5E", "high": "#F59E0B", "medium": "#6366F1"}
    items_html: list[str] = []
    for item in alerts:
        color = sev_colors.get(item.severity, "#64748B")
        items_html.append(
            f'<div style="border-left:4px solid {color};padding:10px 12px;margin:10px 0;'
            'background:#F8FAFC;border-radius:4px;">'
            f'<div style="font-size:14px;font-weight:700;color:#0F172A;">'
            f"{html.escape(item.title)}</div>"
            f'<div style="font-size:13px;color:#334155;margin-top:4px;line-height:1.5;">'
            f"{html.escape(item.detail)}</div>"
            "</div>"
        )

    cta_html = ""
    if dashboard_url:
        radar_link = html.escape(f"{dashboard_url}/radar", quote=True)
        cta_html = (
            '<div style="margin-top:16px;">'
            f'<a href="{radar_link}" style="display:inline-block;padding:8px 16px;'
            "background:#0F172A;color:#F8FAFC;text-decoration:none;border-radius:6px;"
            'font-size:13px;font-weight:600;">进入 TradingBoard 处置 →</a></div>'
        )
    else:
        pass

    banner_bg = "#881337" if has_state2 else "#03050F"
    html_body = (
        '<!doctype html><html lang="zh-CN"><body style="margin:0;padding:16px;'
        'background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;">'
        '<div style="max-width:640px;margin:0 auto;background:#FFFFFF;border-radius:10px;'
        'overflow:hidden;border:1px solid #E2E8F0;">'
        f'<div style="background:{banner_bg};color:#FFFFFF;padding:18px 22px;">'
        '<div style="font-size:11px;letter-spacing:0.08em;opacity:0.8;">'
        "TRADINGBOARD REAL-TIME ALERT</div>"
        '<div style="font-size:19px;font-weight:700;margin-top:4px;">'
        f"{html.escape(urgent_tag)} {len(alerts)} 条新事件（{html.escape(day_label)}）</div>"
        "</div>"
        f'<div style="padding:18px 22px;">{"".join(items_html)}{cta_html}'
        '<div style="margin-top:16px;padding-top:10px;border-top:1px solid #E2E8F0;'
        'font-size:11px;color:#94A3B8;">'
        "零个人隐私与交易指令（oos_accessed=false）。24 小时内相同事件自动去重。"
        "</div></div></div></body></html>"
    )

    return RenderedEmail(
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        as_of=as_of,
        mode="alerts",
        metadata={
            "alert_count": len(alerts),
            "has_state_2": has_state2,
            "kinds": [a.kind for a in alerts],
        },
    )


def _resolve_state_file(state_file: str | Path | None, environ: Mapping[str, str]) -> Path:
    if state_file is not None and str(state_file).strip():
        return Path(str(state_file).strip())
    else:
        pass
    env_file = str(environ.get("TB_NOTIFIER_STATE_FILE") or "").strip()
    if env_file:
        return Path(env_file)
    else:
        pass
    env_dir = str(environ.get("TB_NOTIFIER_STATE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir) / DEFAULT_STATE_FILENAME
    else:
        return Path("data") / "sidecar" / DEFAULT_STATE_FILENAME


def run_notifier(
    *,
    mode: Literal["morning", "alerts"],
    dry_run: bool = False,
    tb_url: str | None = None,
    sidecar_url: str | None = None,
    state_file: str | Path | None = None,
    dedup_hours: float = DEFAULT_DEDUP_HOURS,
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    environ: Mapping[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
    smtp_factory: Callable[..., Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute `morning` digest or `alerts` pusher end-to-end with fail-closed guards."""
    env = os.environ if environ is None else environ
    validate_notifier_environment(env)

    resolved_tb_url = _validate_http_base_url(
        tb_url if tb_url is not None else str(env.get("TB_API_URL") or DEFAULT_TB_API_URL),
        label="TB_API_URL",
        fallback=DEFAULT_TB_API_URL,
    )
    resolved_sidecar_url = _validate_http_base_url(
        sidecar_url
        if sidecar_url is not None
        else str(env.get("TB_SIDECAR_URL") or DEFAULT_SIDECAR_URL),
        label="TB_SIDECAR_URL",
        fallback=DEFAULT_SIDECAR_URL,
    )
    dashboard_url = _validate_optional_dashboard_url(env.get("TB_DASHBOARD_URL"))
    agent_token = str(env.get("TB_AGENT_TOKEN") or "").strip()
    extra_secrets = [agent_token] if agent_token else []

    core_client = _ReadOnlyJsonClient(
        base_url=resolved_tb_url,
        allowed_prefix="/api/",
        agent_token=agent_token,
        timeout=timeout,
        opener=opener,
    )
    sidecar_client = _ReadOnlyJsonClient(
        base_url=resolved_sidecar_url,
        allowed_prefix="/ai/",
        timeout=timeout,
        opener=opener,
    )
    ts = datetime.now(UTC) if now is None else now

    if mode == "morning":
        snapshot = _fetch_core_snapshot(
            core_client,
            sidecar_client=sidecar_client,
            include_morning_brief=True,
        )
        rendered = render_morning_digest(snapshot, dashboard_url=dashboard_url)
        validate_outgoing_privacy(
            subject=rendered.subject,
            text_body=rendered.text_body,
            html_body=rendered.html_body,
            extra_secrets=extra_secrets,
        )
        if dry_run:
            return {
                "mode": "morning",
                "status": "dry_run",
                "sent": False,
                "subject": rendered.subject,
                "text_body": rendered.text_body,
                "html_body": rendered.html_body,
                "as_of": rendered.as_of,
                "metadata": rendered.metadata,
            }
        else:
            smtp_cfg = load_smtp_config(env)
            delivery = send_email(
                rendered,
                smtp_cfg,
                extra_secrets=extra_secrets,
                now=ts,
                smtp_factory=smtp_factory,
            )
            return {
                "mode": "morning",
                "status": "sent",
                "sent": True,
                "subject": rendered.subject,
                "as_of": rendered.as_of,
                "metadata": rendered.metadata,
                "delivery": delivery,
            }
    elif mode == "alerts":
        snapshot = _fetch_core_snapshot(core_client, include_morning_brief=False)
        detected = detect_alerts(snapshot)
        resolved_state = _resolve_state_file(state_file, env)
        existing_state = load_notifier_state(resolved_state)
        active_state = prune_expired_state(existing_state, now=ts, dedup_hours=dedup_hours)

        new_alerts: list[AlertItem] = []
        suppressed_count = 0
        for item in detected:
            if item.fingerprint in active_state:
                suppressed_count += 1
            else:
                new_alerts.append(item)

        if not new_alerts:
            return {
                "mode": "alerts",
                "status": "noop",
                "sent": False,
                "detected_count": len(detected),
                "new_alert_count": 0,
                "suppressed_count": suppressed_count,
                "state_file": str(resolved_state),
            }
        else:
            pass

        as_of = next((a.as_of for a in new_alerts if a.as_of), None)
        rendered = render_alerts_email(new_alerts, as_of=as_of, dashboard_url=dashboard_url)
        validate_outgoing_privacy(
            subject=rendered.subject,
            text_body=rendered.text_body,
            html_body=rendered.html_body,
            extra_secrets=extra_secrets,
        )
        if dry_run:
            return {
                "mode": "alerts",
                "status": "dry_run",
                "sent": False,
                "detected_count": len(detected),
                "new_alert_count": len(new_alerts),
                "suppressed_count": suppressed_count,
                "subject": rendered.subject,
                "text_body": rendered.text_body,
                "html_body": rendered.html_body,
                "state_file": str(resolved_state),
            }
        else:
            smtp_cfg = load_smtp_config(env)
            delivery = send_email(
                rendered,
                smtp_cfg,
                extra_secrets=extra_secrets,
                now=ts,
                smtp_factory=smtp_factory,
            )
            sent_iso = ts.isoformat(timespec="seconds")
            for item in new_alerts:
                active_state[item.fingerprint] = {
                    "kind": item.kind,
                    "summary": item.title,
                    "sent_at": sent_iso,
                }
            save_notifier_state(resolved_state, active_state)
            return {
                "mode": "alerts",
                "status": "sent",
                "sent": True,
                "detected_count": len(detected),
                "new_alert_count": len(new_alerts),
                "suppressed_count": suppressed_count,
                "subject": rendered.subject,
                "delivery": delivery,
                "state_file": str(resolved_state),
            }
    else:
        raise NotifierConfigError(f"Unsupported notifier mode: {mode!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m sidecar.notifier",
        description="TradingBoard Open-Source SMTP/Gmail Morning Digest & Alert Pusher",
    )
    parser.add_argument(
        "--mode",
        choices=("morning", "alerts"),
        default="morning",
        help="Execution mode: 'morning' pre-market digest or 'alerts' deduplicated real-time push",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Render & run privacy checks without sending SMTP mail or mutating dedup state",
    )
    parser.add_argument(
        "--tb-url",
        default=None,
        help="TradingBoard Core base URL (default: TB_API_URL or http://127.0.0.1:4200)",
    )
    parser.add_argument(
        "--sidecar-url",
        default=None,
        help="TradingBoard Sidecar base URL (default: TB_SIDECAR_URL or http://127.0.0.1:4201)",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="Persistent JSON file for 24h alert deduplication (alerts mode)",
    )
    parser.add_argument(
        "--dedup-hours",
        type=float,
        default=DEFAULT_DEDUP_HOURS,
        help="Deduplication window in hours for identical alerts (default: 24)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_HTTP_TIMEOUT_SECONDS,
        help="HTTP read timeout in seconds (default: 15)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON summary to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = run_notifier(
            mode=args.mode,
            dry_run=bool(args.dry_run),
            tb_url=args.tb_url,
            sidecar_url=args.sidecar_url,
            state_file=args.state_file,
            dedup_hours=float(args.dedup_hours),
            timeout=float(args.timeout),
        )
    except NotifierError as exc:
        print(f"ERROR ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("status") == "dry_run":
        print(f"Subject: {result['subject']}")
        print("-" * 60)
        print(result["text_body"], end="")
    elif result.get("status") == "noop":
        print(
            f"[notifier] alerts noop (detected={result['detected_count']}, "
            f"suppressed={result['suppressed_count']})"
        )
    else:
        print(f"[notifier] {result['mode']} sent: {result.get('subject')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
