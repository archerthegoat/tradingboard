"""Thread-safe Ring 1 Action Proposal store & 1-slot Background Job Queue.

Design guarantees (`BARE_IF_LIMIT = 0`):
- Proposals bind a cryptographic single-use `confirm_nonce` verified via `hmac.compare_digest`
  and expire after `PROPOSAL_TTL_SECONDS = 600` (10 minutes).
- Optional atomic `0600` JSON persistence under `TB_SIDECAR_CACHE_DIR` (never leaks paths).
- Thread-safe 1-slot background job queue (`max_workers=1`) keeps 2-vCPU hosts responsive
  during heavy confirmed tasks (strategy/event explore, large Monte Carlo save, autonomous
  Stage 1-3 buy-side equity/sector research).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

PROPOSAL_TTL_SECONDS = 600
MAX_STORED_PROPOSALS = 200
MAX_STORED_JOBS = 100

ProposalStatus = Literal["pending", "confirmed", "cancelled", "expired", "failed"]
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]

_FS_PATH_RE = re.compile(
    r"(?:/[Uu]sers/|/[Hh]ome/|/[Tt]mp/|/[Ee]tc/|/[Vv]ar/|/[Pp]rivate/|/[Oo]pt/|/[Rr]oot/|"
    r"[A-Za-z]:\\|\.local/|file://)"
)


class ActionStoreError(RuntimeError):
    """Base error for Ring 1 proposal lifecycle violations."""


class ProposalNotFoundError(ActionStoreError):
    """Raised when `proposal_id` is unknown."""


class ProposalExpiredError(ActionStoreError):
    """Raised when confirming a proposal past its `expires_at` deadline."""


class ProposalNonceError(ActionStoreError):
    """Raised when `confirm_nonce` is missing or does not match."""


class ProposalStateError(ActionStoreError):
    """Raised when a proposal has already been confirmed, cancelled, or failed."""


def _utc_now(clock: Callable[[], datetime] | None = None) -> datetime:
    dt = datetime.now(UTC) if clock is None else clock()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    else:
        return dt.astimezone(UTC)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(raw: str) -> datetime:
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    else:
        pass
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    else:
        return dt.astimezone(UTC)


def _safe_error_text(exc: Exception, fallback: str = "Background job execution failed") -> str:
    msg = str(exc).strip()
    if not msg or "\\" in msg or _FS_PATH_RE.search(msg) is not None:
        return fallback
    else:
        return msg[:260]


def _write_json_0600(target: Path, payload: Any) -> None:
    """Atomically write JSON with strict `0600` permissions (best-effort on error)."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(f".json.tmp.{os.getpid()}.{secrets.token_hex(4)}")
        raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except OSError:
        pass


@dataclass
class ActionProposal:
    proposal_id: str
    confirm_nonce: str
    tool_name: str
    title: str
    summary: str
    diff_lines: list[str]
    payload: dict[str, Any]
    invalidate_scopes: list[str]
    ledger_warning: str | None
    created_at: str
    expires_at: str
    status: ProposalStatus
    idempotency_key: str
    executed_result: Any = None
    executed_generation: int | None = None
    job_id: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize strictly to the `SidecarActionProposal` frontend contract."""
        return {
            "proposal_id": self.proposal_id,
            "confirm_nonce": self.confirm_nonce,
            "tool_name": self.tool_name,
            "title": self.title,
            "summary": self.summary,
            "diff_lines": list(self.diff_lines),
            "ledger_warning": self.ledger_warning,
            "expires_at": self.expires_at,
            "status": self.status,
        }

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "confirm_nonce": self.confirm_nonce,
            "tool_name": self.tool_name,
            "title": self.title,
            "summary": self.summary,
            "diff_lines": list(self.diff_lines),
            "payload": self.payload,
            "invalidate_scopes": list(self.invalidate_scopes),
            "ledger_warning": self.ledger_warning,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "idempotency_key": self.idempotency_key,
            "executed_generation": self.executed_generation,
            "job_id": self.job_id,
        }

    @classmethod
    def from_storage_dict(cls, raw: dict[str, Any]) -> ActionProposal | None:
        try:
            status_val = str(raw["status"])
            if status_val not in ("pending", "confirmed", "cancelled", "expired", "failed"):
                return None
            else:
                pass
            return cls(
                proposal_id=str(raw["proposal_id"]),
                confirm_nonce=str(raw["confirm_nonce"]),
                tool_name=str(raw["tool_name"]),
                title=str(raw["title"]),
                summary=str(raw["summary"]),
                diff_lines=[str(x) for x in (raw.get("diff_lines") or [])],
                payload=dict(raw.get("payload") or {}),
                invalidate_scopes=[str(x) for x in (raw.get("invalidate_scopes") or [])],
                ledger_warning=(
                    str(raw["ledger_warning"]) if raw.get("ledger_warning") is not None else None
                ),
                created_at=str(raw["created_at"]),
                expires_at=str(raw["expires_at"]),
                status=status_val,  # type: ignore[arg-type]
                idempotency_key=str(raw.get("idempotency_key") or ""),
                executed_generation=(
                    int(raw["executed_generation"])
                    if isinstance(raw.get("executed_generation"), int)
                    and not isinstance(raw.get("executed_generation"), bool)
                    else None
                ),
                job_id=str(raw["job_id"]) if raw.get("job_id") else None,
            )
        except (KeyError, TypeError, ValueError):
            return None


class ActionStore:
    """Thread-safe store for Ring 1 `ActionProposal` records with 600s TTL & single-use nonce."""

    def __init__(
        self,
        *,
        cache_dir: str | Path | None = None,
        ttl_seconds: int = PROPOSAL_TTL_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._ttl_seconds = max(1, int(ttl_seconds))
        self._clock = clock
        self._proposals: dict[str, ActionProposal] = {}
        self._load_from_disk()

    def _storage_path(self) -> Path | None:
        if self._cache_dir is None:
            return None
        else:
            return self._cache_dir / "action_proposals.json"

    def _load_from_disk(self) -> None:
        path = self._storage_path()
        if path is None or not path.is_file():
            return
        else:
            pass
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, list):
            return
        else:
            pass
        with self._lock:
            for item in raw[-MAX_STORED_PROPOSALS:]:
                if not isinstance(item, dict):
                    continue
                else:
                    pass
                prop = ActionProposal.from_storage_dict(item)
                if prop is not None:
                    self._proposals[prop.proposal_id] = prop
                else:
                    pass
            self._expire_stale_locked()

    def _persist_locked(self) -> None:
        path = self._storage_path()
        if path is None:
            return
        else:
            pass
        items = list(self._proposals.values())[-MAX_STORED_PROPOSALS:]
        _write_json_0600(path, [p.to_storage_dict() for p in items])

    def _expire_stale_locked(self) -> bool:
        now = _utc_now(self._clock)
        changed = False
        for prop in self._proposals.values():
            if prop.status == "pending":
                try:
                    exp = _parse_iso(prop.expires_at)
                except ValueError:
                    prop.status = "expired"
                    changed = True
                    continue
                if now >= exp:
                    prop.status = "expired"
                    changed = True
                else:
                    pass
            else:
                pass
        return changed

    def create_proposal(
        self,
        *,
        tool_name: str,
        title: str,
        summary: str,
        diff_lines: Sequence[str],
        payload: dict[str, Any],
        invalidate_scopes: Sequence[str],
        ledger_warning: str | None = None,
        idempotency_key: str | None = None,
    ) -> ActionProposal:
        """Create and persist a pending Ring 1 `ActionProposal` (deduped by `idempotency_key`)."""
        canon_payload = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        idem = (
            idempotency_key.strip()
            if idempotency_key and idempotency_key.strip()
            else hashlib.sha256(f"{tool_name}|{canon_payload}".encode()).hexdigest()[:32]
        )

        with self._lock:
            self._expire_stale_locked()
            for existing in self._proposals.values():
                if existing.status == "pending" and existing.idempotency_key == idem:
                    return existing
                else:
                    pass

            now = _utc_now(self._clock)
            expires = now + timedelta(seconds=self._ttl_seconds)
            proposal = ActionProposal(
                proposal_id=f"prop_{secrets.token_hex(8)}",
                confirm_nonce=secrets.token_urlsafe(24),
                tool_name=tool_name.strip(),
                title=title.strip()[:160],
                summary=summary.strip()[:400],
                diff_lines=[str(line)[:260] for line in diff_lines[:30]],
                payload=dict(payload),
                invalidate_scopes=list(
                    dict.fromkeys(str(s).strip() for s in invalidate_scopes if s)
                ),
                ledger_warning=ledger_warning.strip()[:400] if ledger_warning else None,
                created_at=_iso_utc(now),
                expires_at=_iso_utc(expires),
                status="pending",
                idempotency_key=idem,
            )
            self._proposals[proposal.proposal_id] = proposal
            if len(self._proposals) > MAX_STORED_PROPOSALS:
                oldest_keys = list(self._proposals.keys())[:-MAX_STORED_PROPOSALS]
                for old_key in oldest_keys:
                    self._proposals.pop(old_key, None)
            else:
                pass
            self._persist_locked()
            return proposal

    def get_proposal(self, proposal_id: str) -> ActionProposal | None:
        with self._lock:
            changed = self._expire_stale_locked()
            if changed:
                self._persist_locked()
            else:
                pass
            return self._proposals.get(proposal_id)

    def consume_for_confirm(self, proposal_id: str, confirm_nonce: str) -> ActionProposal:
        """Atomically verify & consume a single-use `confirm_nonce` for execution."""
        cleaned_nonce = str(confirm_nonce or "").strip()
        with self._lock:
            changed = self._expire_stale_locked()
            prop = self._proposals.get(proposal_id)
            if prop is None:
                if changed:
                    self._persist_locked()
                else:
                    pass
                raise ProposalNotFoundError(f"Action proposal not found: {proposal_id}")
            else:
                pass
            if prop.status == "expired":
                if changed:
                    self._persist_locked()
                else:
                    pass
                raise ProposalExpiredError("Action proposal has expired")
            elif prop.status != "pending":
                raise ProposalStateError(f"Action proposal is already {prop.status}")
            else:
                pass
            if not cleaned_nonce or not hmac.compare_digest(prop.confirm_nonce, cleaned_nonce):
                raise ProposalNonceError("Invalid or missing confirm_nonce")
            else:
                pass
            # Single-use lock: transition before releasing so concurrent replay fails.
            prop.status = "confirmed"
            self._persist_locked()
            return prop

    def record_execution(
        self,
        proposal_id: str,
        *,
        result: Any,
        new_generation: int | None = None,
        job_id: str | None = None,
    ) -> None:
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if prop is not None:
                prop.executed_result = result
                prop.executed_generation = new_generation
                prop.job_id = job_id
                self._persist_locked()
            else:
                pass

    def mark_failed(self, proposal_id: str) -> None:
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if prop is not None:
                prop.status = "failed"
                self._persist_locked()
            else:
                pass

    def cancel_proposal(
        self,
        proposal_id: str,
        *,
        confirm_nonce: str | None = None,
    ) -> ActionProposal:
        with self._lock:
            changed = self._expire_stale_locked()
            prop = self._proposals.get(proposal_id)
            if prop is None:
                if changed:
                    self._persist_locked()
                else:
                    pass
                raise ProposalNotFoundError(f"Action proposal not found: {proposal_id}")
            else:
                pass
            if prop.status == "expired":
                if changed:
                    self._persist_locked()
                else:
                    pass
                raise ProposalExpiredError("Action proposal has expired")
            elif prop.status != "pending":
                raise ProposalStateError(f"Action proposal is already {prop.status}")
            else:
                pass
            if confirm_nonce is not None:
                cleaned = str(confirm_nonce).strip()
                if not cleaned or not hmac.compare_digest(prop.confirm_nonce, cleaned):
                    raise ProposalNonceError("Invalid confirm_nonce for cancel")
                else:
                    pass
            else:
                pass
            prop.status = "cancelled"
            self._persist_locked()
            return prop

    def pending_count(self) -> int:
        with self._lock:
            if self._expire_stale_locked():
                self._persist_locked()
            else:
                pass
            return sum(1 for p in self._proposals.values() if p.status == "pending")


@dataclass
class BackgroundJob:
    job_id: str
    tool_name: str
    status: JobStatus
    progress_pct: int = 0
    stage: str | None = None
    summary: str | None = None
    result: Any = None
    error: str | None = None
    new_generation: int | None = None
    invalidate_scopes: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize strictly to the `SidecarJobStatus` frontend contract."""
        return {
            "job_id": self.job_id,
            "tool_name": self.tool_name,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "stage": self.stage,
            "summary": self.summary,
            "result": self.result,
            "error": self.error,
            "new_generation": self.new_generation,
            "invalidate_scopes": list(self.invalidate_scopes),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


JobProgressCallback = Callable[[int, str, str | None], None]


class SingleSlotJobQueue:
    """Thread-safe 1-slot background worker queue (`max_workers=1`) for 2-vCPU safety."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._lock = threading.RLock()
        self._clock = clock
        self._jobs: dict[str, BackgroundJob] = {}
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tb-sidecar-job")

    def submit_job(
        self,
        *,
        tool_name: str,
        fn: Callable[[JobProgressCallback], dict[str, Any]],
        invalidate_scopes: Sequence[str] = (),
        initial_stage: str = "queued",
        summary: str | None = None,
    ) -> BackgroundJob:
        now_iso = _iso_utc(_utc_now(self._clock))
        job = BackgroundJob(
            job_id=f"job_{secrets.token_hex(8)}",
            tool_name=tool_name.strip(),
            status="queued",
            progress_pct=0,
            stage=initial_stage,
            summary=summary,
            invalidate_scopes=list(dict.fromkeys(str(s).strip() for s in invalidate_scopes if s)),
            created_at=now_iso,
            updated_at=now_iso,
        )
        with self._lock:
            self._jobs[job.job_id] = job
            if len(self._jobs) > MAX_STORED_JOBS:
                oldest_keys = list(self._jobs.keys())[:-MAX_STORED_JOBS]
                for old_key in oldest_keys:
                    if self._jobs[old_key].status not in ("queued", "running"):
                        self._jobs.pop(old_key, None)
                    else:
                        pass
            else:
                pass

        def _update_progress(pct: int, stage: str, msg: str | None = None) -> None:
            with self._lock:
                cur = self._jobs.get(job.job_id)
                if cur is None:
                    return
                else:
                    pass
                cur.progress_pct = max(0, min(100, int(pct)))
                cur.stage = stage.strip()[:120]
                if msg is not None:
                    cur.summary = msg.strip()[:300]
                else:
                    pass
                cur.updated_at = _iso_utc(_utc_now(self._clock))

        def _runner() -> None:
            with self._lock:
                cur = self._jobs.get(job.job_id)
                if cur is None:
                    return
                else:
                    pass
                cur.status = "running"
                cur.progress_pct = max(cur.progress_pct, 5)
                cur.stage = "running"
                cur.updated_at = _iso_utc(_utc_now(self._clock))
            try:
                res = fn(_update_progress)
            except Exception as exc:
                with self._lock:
                    cur = self._jobs.get(job.job_id)
                    if cur is not None:
                        cur.status = "failed"
                        cur.error = _safe_error_text(exc)
                        cur.stage = "failed"
                        cur.updated_at = _iso_utc(_utc_now(self._clock))
                    else:
                        pass
                return

            with self._lock:
                cur = self._jobs.get(job.job_id)
                if cur is None:
                    return
                else:
                    pass
                cur.status = "succeeded"
                cur.progress_pct = 100
                cur.stage = "done"
                cur.result = res
                if isinstance(res, dict):
                    raw_gen = res.get("new_generation", res.get("generation"))
                    if isinstance(raw_gen, int) and not isinstance(raw_gen, bool):
                        cur.new_generation = raw_gen
                    else:
                        pass
                    extra_scopes = res.get("invalidate_scopes")
                    if isinstance(extra_scopes, list):
                        merged = list(cur.invalidate_scopes) + [
                            str(s).strip() for s in extra_scopes if s
                        ]
                        cur.invalidate_scopes = list(dict.fromkeys(merged))
                    else:
                        pass
                    if isinstance(res.get("summary"), str) and res["summary"].strip():
                        cur.summary = res["summary"].strip()[:300]
                    else:
                        pass
                else:
                    pass
                cur.updated_at = _iso_utc(_utc_now(self._clock))

        self._executor.submit(_runner)
        return job

    def get_job(self, job_id: str) -> BackgroundJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def running_job_id(self) -> str | None:
        with self._lock:
            for job in self._jobs.values():
                if job.status == "running":
                    return job.job_id
                else:
                    pass
            for job in self._jobs.values():
                if job.status == "queued":
                    return job.job_id
                else:
                    pass
            return None

    def active_jobs_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in ("queued", "running"))

    def shutdown(self, *, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait)
