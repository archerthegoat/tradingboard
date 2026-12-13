"""Structured `tb.error/1` error envelope and 10 deterministic semantic exit codes (v4 Wave 1B)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

ERROR_SCHEMA_VERSION = "tb.error/1"
ERROR_ENVELOPE_VERSION = "1.1"

# 10 deterministic semantic exit codes for AI-Native agent control plane.
EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_VALIDATION = 10
EXIT_NOT_FOUND = 11
EXIT_QUANT_GATE_BLOCKED = 12
EXIT_VERSION_CONFLICT = 13
EXIT_AUTH_REQUIRED = 14
EXIT_DATA_OR_SLA_ERROR = 20
EXIT_LEDGER_CORRUPT = 21

SEMANTIC_EXIT_CODES: dict[str, int] = {
    "ok": EXIT_OK,
    "internal_error": EXIT_INTERNAL,
    "usage_error": EXIT_USAGE,
    "validation_error": EXIT_VALIDATION,
    "not_found": EXIT_NOT_FOUND,
    "quant_gate_blocked": EXIT_QUANT_GATE_BLOCKED,
    "version_conflict": EXIT_VERSION_CONFLICT,
    "auth_required": EXIT_AUTH_REQUIRED,
    "data_or_sla_error": EXIT_DATA_OR_SLA_ERROR,
    "ledger_corrupt": EXIT_LEDGER_CORRUPT,
}


class CliError(Exception):
    """Structured CLI failure carrying deterministic exit code, machine code, and details."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int = EXIT_INTERNAL,
        code: str = "internal_error",
        category: str = "internal_error",
        http_status: int | None = 500,
        retryable: bool = False,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.code = code
        self.category = category
        self.http_status = http_status
        self.retryable = retryable
        self.details: dict[str, Any] = dict(details) if details is not None else {}


def validation_error(
    message: str,
    *,
    code: str = "validation_error",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_VALIDATION,
        code=code,
        category="validation_error",
        http_status=422,
        retryable=False,
        details=details,
    )


def not_found_error(
    message: str,
    *,
    code: str = "not_found",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_NOT_FOUND,
        code=code,
        category="not_found",
        http_status=404,
        retryable=False,
        details=details,
    )


def quant_gate_error(
    message: str,
    *,
    code: str = "quant_gate_blocked",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_QUANT_GATE_BLOCKED,
        code=code,
        category="quant_gate_blocked",
        http_status=409,
        retryable=False,
        details=details,
    )


def version_conflict_error(
    message: str,
    *,
    code: str = "version_conflict",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_VERSION_CONFLICT,
        code=code,
        category="version_conflict",
        http_status=412,
        retryable=False,
        details=details,
    )


def auth_required_error(
    message: str,
    *,
    code: str = "auth_required",
    http_status: int = 401,
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_AUTH_REQUIRED,
        code=code,
        category="auth_required",
        http_status=http_status,
        retryable=False,
        details=details,
    )


def data_or_sla_error(
    message: str,
    *,
    code: str = "data_or_sla_error",
    retryable: bool = True,
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_DATA_OR_SLA_ERROR,
        code=code,
        category="data_or_sla_error",
        http_status=503,
        retryable=retryable,
        details=details,
    )


def ledger_corrupt_error(
    message: str,
    *,
    code: str = "ledger_chain_corrupt",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_LEDGER_CORRUPT,
        code=code,
        category="ledger_corrupt",
        http_status=409,
        retryable=False,
        details=details,
    )


def internal_error(
    message: str,
    *,
    code: str = "internal_error",
    details: Mapping[str, Any] | None = None,
) -> CliError:
    return CliError(
        message,
        exit_code=EXIT_INTERNAL,
        code=code,
        category="internal_error",
        http_status=500,
        retryable=False,
        details=details,
    )


def from_http_status(
    status_code: int,
    message: str,
    *,
    code: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> CliError:
    """Map an HTTP status code and payload detail into a deterministic semantic CliError."""
    if status_code == 400:
        return CliError(
            message,
            exit_code=EXIT_USAGE,
            code=code or "bad_request",
            category="usage_error",
            http_status=400,
            retryable=False,
            details=details,
        )
    elif status_code in (401, 403):
        return auth_required_error(
            message,
            code=code or ("forbidden" if status_code == 403 else "auth_required"),
            http_status=status_code,
            details=details,
        )
    elif status_code == 404:
        return not_found_error(message, code=code or "not_found", details=details)
    elif status_code == 409:
        lowered = (code or "").lower()
        if "ledger" in lowered or "哈希链" in message or "账本完整性" in message:
            return ledger_corrupt_error(
                message,
                code=code or "ledger_chain_corrupt",
                details=details,
            )
        else:
            return quant_gate_error(
                message,
                code=code or "quant_gate_blocked",
                details=details,
            )
    elif status_code == 412:
        return version_conflict_error(message, code=code or "version_conflict", details=details)
    elif status_code == 422:
        return validation_error(message, code=code or "validation_error", details=details)
    elif status_code in (502, 503, 504):
        return data_or_sla_error(
            message,
            code=code or f"http_{status_code}",
            retryable=True,
            details=details,
        )
    else:
        return CliError(
            message,
            exit_code=EXIT_INTERNAL,
            code=code or f"http_{status_code}",
            category="internal_error",
            http_status=status_code,
            retryable=status_code >= 500,
            details=details,
        )


def format_error_envelope(exc: CliError, *, command: str | None = None) -> dict[str, Any]:
    """Build the canonical `tb.error/1` JSON error object."""
    return {
        "schema_version": ERROR_SCHEMA_VERSION,
        "envelope_version": ERROR_ENVELOPE_VERSION,
        "ok": False,
        "command": command,
        "error": {
            "code": exc.code,
            "http_status": exc.http_status,
            "category": exc.category,
            "message": exc.message,
            "retryable": exc.retryable,
            "details": dict(exc.details),
        },
    }


def render_error(
    exc: CliError,
    *,
    command: str | None = None,
    output_format: str = "json",
    compact: bool = False,
) -> str:
    """Render a `CliError` as `tb.error/1` JSON (JSON mode) or human text (`--format md`)."""
    if output_format == "md":
        return f"tb: error: {exc.message}\n"
    else:
        payload = format_error_envelope(exc, command=command)
        if compact:
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        else:
            return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
