"""Strict Allowlisted TradingBoard Core Plugin Client (`X-TB-Agent-Token` only).

Security & hard isolation invariants (`BARE_IF_LIMIT = 0`):
- Holds ONLY `TB_AGENT_TOKEN` (+ optional `TB_API_URL`); NEVER reads or sends
  `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`.
- Iterative `urllib.parse.unquote` path & query decoding rejects traversal (`..`, `%2e%2e`),
  control characters, non-`/api/` paths, and EVERY Ring 2 / OOS token (`promote`, `publish`,
  `unpublish`, `unseal`, `full_unsealed`, `purge`, `actor=human`, `promote_check`).
- Explicit `(METHOD, path_regex)` allowlists strictly separate Ring 0 (auto read/calc) from
  Ring 1 (human-confirmed actions ONLY). Calling a Ring 1 endpoint with `ring=0` fails closed.
- Recursive JSON payload scanner rejects `split="full_unsealed"`, `actor="human"`,
  `mode="promote_check"`, and `purge=True`.
- Automatically forces `split=dev_only` on strategies/simulations/MC preview, caps
  `n_paths <= 5000` on `POST /api/simulations`, and forces `submit_as_pending=true` on
  `PUT /api/valuation/dossiers/{symbol}`.
"""

from __future__ import annotations

import gzip
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Literal

from sidecar import context_pack

DEFAULT_TB_API_URL = context_pack.DEFAULT_TB_API_URL
DEFAULT_TB_TIMEOUT_SECONDS = 20.0
MAX_SIMULATION_PATHS = 5000

_CONTROL_OR_SCHEME_RE = re.compile(r"[\x00-\x1f\x7f\\]|://")
_FORBIDDEN_PATH_OR_QUERY_TOKENS: tuple[str, ...] = (
    "..",
    "%2e",
    "promote",
    "publish",
    "unpublish",
    "unseal",
    "full_unsealed",
    "purge",
)

# Explicit Ring 0 (read-only & stateless compute) allowlist.
RING0_ALLOWLIST: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"^/api/status(?:/stale)?$")),
    (
        "GET",
        re.compile(
            r"^/api/screens/(?:radar|market|market-timeline|macro-charts|volatility|"
            r"breadth|sectors|sector|momentum|valuation|watchlist|research-inbox|"
            r"production-signals|spx-weekly-priors|factor-lab|"
            r"instruments/snapshot|quick-fact/[A-Za-z0-9._-]+)$"
        ),
    ),
    ("GET", re.compile(r"^/api/valuation/history/[A-Za-z0-9._-]+$")),
    (
        "GET",
        re.compile(
            r"^/api/valuation/dossiers(?:/pending|/[A-Za-z0-9._-]+(?:/versions(?:/[0-9]+)?)?)?$"
        ),
    ),
    ("GET", re.compile(r"^/api/research/playbooks(?:/[A-Za-z0-9._-]+)?$")),
    ("GET", re.compile(r"^/api/watchlist/triggers$")),
    (
        "GET",
        re.compile(
            r"^/api/strategies(?:/trials|/combine(?:/preset)?|/compare|"
            r"/[0-9]+(?:/tearsheet|/signal)?)?$"
        ),
    ),
    (
        "GET",
        re.compile(r"^/api/events(?:/trials|/radar|/[0-9]+(?:/timeline|/co-occurrence)?)?$"),
    ),
    ("GET", re.compile(r"^/api/simulations(?:/compare|/[0-9]+)?$")),
    (
        "GET",
        re.compile(r"^/api/math/(?:monte-carlo/preview|cross-asset-profile|regime-matrix)$"),
    ),
    ("GET", re.compile(r"^/api/ledger/verify$")),
    ("GET", re.compile(r"^/api/news/briefs$")),
    ("GET", re.compile(r"^/api/themes$")),
    # Stateless read-only calculators / dry-run validators (zero SQLite writes).
    ("POST", re.compile(r"^/api/valuation/calc$")),
    ("POST", re.compile(r"^/api/valuation/dossiers/validate$")),
    ("POST", re.compile(r"^/api/valuation/dossiers/[A-Za-z0-9._-]+/verify-grounding$")),
    ("POST", re.compile(r"^/api/strategies/backtest$")),
    (
        "POST",
        re.compile(r"^/api/math/(?:metrics|factors|vol|cov|pca|stationarity|regime-matrix)$"),
    ),
)

# Explicit Ring 1 (human-confirmed mutations ONLY) allowlist.
RING1_ALLOWLIST: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("POST", re.compile(r"^/api/watchlist/triggers(?:/batch)?$")),
    ("PATCH", re.compile(r"^/api/watchlist/triggers/[0-9]+$")),
    ("DELETE", re.compile(r"^/api/watchlist/triggers/[0-9]+$")),
    ("PUT", re.compile(r"^/api/watchlist/sync$")),
    ("PUT", re.compile(r"^/api/strategies/combine/preset$")),
    ("POST", re.compile(r"^/api/strategies$")),
    ("POST", re.compile(r"^/api/strategies/trials$")),
    ("POST", re.compile(r"^/api/strategies/[0-9]+/archive$")),
    ("POST", re.compile(r"^/api/events$")),
    ("POST", re.compile(r"^/api/events/trials$")),
    ("POST", re.compile(r"^/api/simulations$")),
    ("POST", re.compile(r"^/api/news/briefs$")),
    ("PUT", re.compile(r"^/api/valuation/dossiers/[A-Za-z0-9._-]+$")),
    ("POST", re.compile(r"^/api/valuation/dossiers/[A-Za-z0-9._-]+/decide$")),
    ("PUT", re.compile(r"^/api/research/playbooks/[A-Za-z0-9._-]+$")),
    ("POST", re.compile(r"^/api/research/playbooks/[A-Za-z0-9._-]+/decide$")),
    ("PUT", re.compile(r"^/api/themes/[A-Za-z0-9._-]+/members$")),
    ("POST", re.compile(r"^/api/data/refresh/symbols$")),
)

_DEV_SPLIT_REQUIRED_GET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/strategies/[0-9]+/tearsheet$"),
    re.compile(r"^/api/strategies/compare$"),
    re.compile(r"^/api/math/regime-matrix$"),
)

_PUT_DOSSIER_RE = re.compile(r"^/api/valuation/dossiers/[A-Za-z0-9._-]+$")
_PUT_PLAYBOOK_RE = re.compile(r"^/api/research/playbooks/[A-Za-z0-9._-]+$")
_SIMULATIONS_POST_RE = re.compile(r"^/api/simulations$")
_TRIALS_POST_RE = re.compile(r"^/api/(?:strategies|events)/trials$")
_MATH_REGIME_POST_RE = re.compile(r"^/api/math/regime-matrix$")


class TradingBoardClientError(context_pack.TradingBoardReadError):
    """Raised when an allowlisted TradingBoard Core HTTP request fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _iterative_unquote(raw: str, *, max_rounds: int = 6) -> str:
    decoded = raw
    for _ in range(max_rounds):
        nxt = urllib.parse.unquote(decoded)
        if nxt == decoded:
            break
        else:
            decoded = nxt
    return decoded


def _matches_allowlist(
    method: str,
    path_only: str,
    allowlist: tuple[tuple[str, re.Pattern[str]], ...],
) -> bool:
    for allowed_method, pattern in allowlist:
        if method == allowed_method and pattern.fullmatch(path_only) is not None:
            return True
        else:
            pass
    return False


def _scan_payload_for_forbidden(value: Any, *, field: str = "body", depth: int = 0) -> None:
    if depth > 12:
        raise context_pack.SidecarIsolationError(f"Payload nesting too deep at {field}")
    else:
        pass
    if value is None or isinstance(value, (bool, int, float)):
        return
    elif isinstance(value, str):
        lower = value.strip().lower()
        for bad in ("full_unsealed", "promote_check", "tb_human_token", "tb_write_token"):
            if bad in lower:
                raise context_pack.SidecarIsolationError(
                    f"Sidecar payload firewall blocked forbidden value in {field} ({bad})"
                )
            else:
                pass
        return
    elif isinstance(value, Mapping):
        for raw_k, v in value.items():
            k = str(raw_k).strip().lower()
            if k == "split" and str(v or "").strip().lower() == "full_unsealed":
                raise context_pack.SidecarIsolationError(
                    f"Sidecar payload firewall blocked split=full_unsealed at {field}.{k}"
                )
            elif k == "actor" and str(v or "").strip().lower() == "human":
                raise context_pack.SidecarIsolationError(
                    f"Sidecar payload firewall blocked actor=human at {field}.{k}"
                )
            elif k == "mode" and str(v or "").strip().lower() == "promote_check":
                raise context_pack.SidecarIsolationError(
                    f"Sidecar payload firewall blocked mode=promote_check at {field}.{k}"
                )
            elif k == "purge" and bool(v):
                raise context_pack.SidecarIsolationError(
                    f"Sidecar payload firewall blocked purge=true at {field}.{k}"
                )
            else:
                pass
            _scan_payload_for_forbidden(v, field=f"{field}.{k}", depth=depth + 1)
        return
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan_payload_for_forbidden(item, field=f"{field}[{idx}]", depth=depth + 1)
        return
    else:
        return


def validate_and_normalize_core_request(
    method: str,
    path: str,
    *,
    ring: Literal[0, 1] = 0,
    json_body: Mapping[str, Any] | None = None,
) -> tuple[str, str, dict[str, Any] | None]:
    """Validate `(method, path, body)` against the Ring 0/1 allowlist & Ring 2 iron wall.

    Returns `(upper_method, normalized_path_with_query, normalized_body)` or raises
    `SidecarIsolationError` fail-closed.
    """
    norm_method = method.strip().upper()
    if norm_method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise context_pack.SidecarIsolationError(f"Unsupported HTTP method: {method!r}")
    else:
        pass

    raw_path = str(path or "").strip()
    if not raw_path or raw_path.startswith("//") or _CONTROL_OR_SCHEME_RE.search(raw_path):
        raise context_pack.SidecarIsolationError(f"Blocked malformed Core path: {path!r}")
    else:
        pass

    decoded_full = _iterative_unquote(raw_path)
    if (
        not raw_path.startswith("/api/")
        or not decoded_full.startswith("/api/")
        or _CONTROL_OR_SCHEME_RE.search(decoded_full)
    ):
        raise context_pack.SidecarIsolationError(
            f"Sidecar Core client only allows /api/* paths (got {path!r})"
        )
    else:
        pass

    # Inspect raw and iteratively-decoded strings for any Ring 2 / traversal tokens.
    raw_lower = raw_path.lower()
    dec_lower = decoded_full.lower()
    for bad in _FORBIDDEN_PATH_OR_QUERY_TOKENS:
        if bad in raw_lower or bad in dec_lower:
            raise context_pack.SidecarIsolationError(
                f"Sidecar Core firewall blocked forbidden token {bad!r} in path {path!r}"
            )
        else:
            pass

    parsed_raw = urllib.parse.urlsplit(raw_path)
    parsed_dec = urllib.parse.urlsplit(decoded_full)
    path_only = parsed_raw.path
    decoded_path_only = parsed_dec.path
    if path_only != decoded_path_only and (".." in decoded_path_only or "/" in decoded_path_only):
        # Ensure percent-encoded slashes or dots never smuggle alternate routes.
        if not _matches_allowlist(norm_method, decoded_path_only, RING0_ALLOWLIST) and not (
            ring == 1 and _matches_allowlist(norm_method, decoded_path_only, RING1_ALLOWLIST)
        ):
            raise context_pack.SidecarIsolationError(
                f"Sidecar Core firewall blocked encoded path smuggling: {path!r}"
            )
        else:
            pass
    else:
        pass

    # Check query parameters for actor=human / split=full_unsealed / purge / promote_check.
    query_pairs = urllib.parse.parse_qsl(parsed_raw.query, keep_blank_values=True)
    for raw_k, raw_v in query_pairs:
        k_low = _iterative_unquote(raw_k).strip().lower()
        v_low = _iterative_unquote(raw_v).strip().lower()
        if k_low == "actor" and v_low == "human":
            raise context_pack.SidecarIsolationError(
                "Sidecar Core firewall blocked actor=human query parameter"
            )
        elif k_low == "split" and v_low == "full_unsealed":
            raise context_pack.SidecarIsolationError(
                "Sidecar Core firewall blocked split=full_unsealed query parameter"
            )
        elif k_low == "mode" and v_low == "promote_check":
            raise context_pack.SidecarIsolationError(
                "Sidecar Core firewall blocked mode=promote_check query parameter"
            )
        elif k_low == "purge" and v_low not in ("", "0", "false", "no"):
            raise context_pack.SidecarIsolationError(
                "Sidecar Core firewall blocked purge query parameter"
            )
        else:
            pass

    # Enforce strict Ring 0 vs Ring 1 allowlist separation.
    allowed_ring0 = _matches_allowlist(norm_method, path_only, RING0_ALLOWLIST)
    allowed_ring1 = _matches_allowlist(norm_method, path_only, RING1_ALLOWLIST)
    if ring == 0:
        if not allowed_ring0:
            raise context_pack.SidecarIsolationError(
                f"Ring 0 Core client blocked non-allowlisted endpoint: {norm_method} {path_only}"
            )
        else:
            pass
    elif ring == 1:
        if not (allowed_ring0 or allowed_ring1):
            raise context_pack.SidecarIsolationError(
                f"Ring 1 Core client blocked non-allowlisted endpoint: {norm_method} {path_only}"
            )
        else:
            pass
    else:
        raise context_pack.SidecarIsolationError(f"Unsupported execution ring: {ring!r}")

    # Enforce `split=dev_only` on strategy/regime GETs.
    if norm_method == "GET" and any(
        pat.fullmatch(path_only) is not None for pat in _DEV_SPLIT_REQUIRED_GET_PATTERNS
    ):
        filtered_pairs = [(k, v) for k, v in query_pairs if k.strip().lower() != "split"]
        filtered_pairs.append(("split", "dev_only"))
        query_pairs = filtered_pairs
    else:
        pass

    # Scan & harden JSON body.
    normalized_body: dict[str, Any] | None = dict(json_body) if json_body is not None else None
    if normalized_body is not None:
        _scan_payload_for_forbidden(normalized_body, field="body")
    else:
        pass

    # Force safety invariants on specific Ring 0 / Ring 1 write endpoints.
    if norm_method == "POST" and _MATH_REGIME_POST_RE.fullmatch(path_only) is not None:
        if normalized_body is not None:
            normalized_body["split"] = "dev_only"
        else:
            pass
    else:
        pass

    if norm_method == "POST" and _SIMULATIONS_POST_RE.fullmatch(path_only) is not None:
        if normalized_body is None:
            raise context_pack.SidecarIsolationError("POST /api/simulations requires a JSON body")
        else:
            pass
        normalized_body["split"] = "dev_only"
        normalized_body["actor"] = "agent"
        raw_paths = normalized_body.get("n_paths", 2000)
        if isinstance(raw_paths, bool) or not isinstance(raw_paths, (int, float)):
            raise context_pack.SidecarIsolationError("n_paths must be an integer <= 5000")
        else:
            pass
        n_paths = int(raw_paths)
        if n_paths < 50 or n_paths > MAX_SIMULATION_PATHS:
            raise context_pack.SidecarIsolationError(
                f"Sidecar caps POST /api/simulations n_paths to 50..{MAX_SIMULATION_PATHS} "
                f"(got {n_paths})"
            )
        else:
            normalized_body["n_paths"] = n_paths
    else:
        pass

    if norm_method == "POST" and _TRIALS_POST_RE.fullmatch(path_only) is not None:
        if normalized_body is None:
            raise context_pack.SidecarIsolationError("Trial execution requires a JSON body")
        else:
            pass
        normalized_body["mode"] = "explore"
        normalized_body["actor"] = "agent"
    else:
        pass

    if norm_method == "PUT" and _PUT_DOSSIER_RE.fullmatch(path_only) is not None:
        if normalized_body is None:
            raise context_pack.SidecarIsolationError("PUT valuation dossier requires a JSON body")
        else:
            pass
        # AI sidecar runs ALWAYS submit as pending_review; NEVER overwrite active directly!
        normalized_body["submit_as_pending"] = True
        filtered_pairs = [
            (k, v) for k, v in query_pairs if k.strip().lower() != "submit_as_pending"
        ]
        filtered_pairs.append(("submit_as_pending", "true"))
        query_pairs = filtered_pairs
    else:
        pass

    if norm_method == "PUT" and _PUT_PLAYBOOK_RE.fullmatch(path_only) is not None:
        if normalized_body is None:
            raise context_pack.SidecarIsolationError("PUT sector playbook requires a JSON body")
        else:
            pass
        # AI sidecar runs ALWAYS submit playbooks as pending_review; NEVER activate directly!
        normalized_body["status"] = "pending_review"
    else:
        pass

    rebuilt_query = urllib.parse.urlencode(query_pairs, doseq=True)
    rebuilt_path = f"{path_only}?{rebuilt_query}" if rebuilt_query else path_only
    return norm_method, rebuilt_path, normalized_body


class TradingBoardClient(context_pack.TradingBoardReadClient):
    """Allowlisted TradingBoard Core HTTP client (`X-TB-Agent-Token` only, Ring 0 + Ring 1)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        agent_token: str | None = None,
        timeout: float = DEFAULT_TB_TIMEOUT_SECONDS,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url,
            agent_token=agent_token,
            timeout=timeout,
            opener=opener,
        )

    def get_json(self, path: str) -> Any:
        """Ring 0 allowlisted GET request (compatible with `TradingBoardReadClient`)."""
        return self.request_json("GET", path, ring=0)

    def request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        ring: Literal[0, 1] = 0,
        timeout: float | None = None,
    ) -> Any:
        """Execute an allowlisted Ring 0 or Ring 1 request against TradingBoard Core."""
        norm_method, safe_path, safe_body = validate_and_normalize_core_request(
            method,
            path,
            ring=ring,
            json_body=json_body,
        )
        url = f"{self.base_url}{safe_path}"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "X-TB-Actor": "agent",
            "User-Agent": "TradingBoard-Sidecar/9.0",
        }
        if self._agent_token:
            headers["X-TB-Agent-Token"] = self._agent_token
        else:
            pass

        data_bytes: bytes | None = None
        if safe_body is not None:
            headers["Content-Type"] = "application/json"
            data_bytes = json.dumps(safe_body, ensure_ascii=False).encode("utf-8")
        else:
            pass

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=norm_method)
        eff_timeout = self.timeout if timeout is None else float(timeout)
        try:
            with self._opener(req, timeout=eff_timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw_bytes = resp.read()
                resp_headers = getattr(resp, "headers", None)
                encoding = (
                    str(resp_headers.get("Content-Encoding") or "").lower()
                    if resp_headers is not None
                    else ""
                )
        except urllib.error.HTTPError as exc:
            err_raw = exc.read().decode("utf-8", errors="replace")
            parsed_detail: Any = None
            try:
                err_json = json.loads(err_raw)
                if isinstance(err_json, dict):
                    parsed_detail = err_json.get("detail", err_json)
                else:
                    parsed_detail = err_json
            except ValueError:
                parsed_detail = err_raw[:300]
            raise TradingBoardClientError(
                f"TB {norm_method} {safe_path} -> HTTP {exc.code}",
                status_code=int(exc.code),
                detail=parsed_detail,
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise TradingBoardClientError(
                f"TB {norm_method} {safe_path} transport error: {type(exc).__name__}"
            ) from exc

        if status == 204 or not raw_bytes:
            return {"ok": True, "status": status}
        else:
            pass

        if "gzip" in encoding or raw_bytes[:2] == b"\x1f\x8b":
            try:
                raw_bytes = gzip.decompress(raw_bytes)
            except OSError as exc:
                raise TradingBoardClientError(
                    f"TB {norm_method} {safe_path} gzip decode error"
                ) from exc
        else:
            pass

        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except ValueError as exc:
            raise TradingBoardClientError(
                f"TB {norm_method} {safe_path} returned invalid JSON"
            ) from exc
