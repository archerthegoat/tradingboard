"""Isolated DeepSeek Sidecar AI Harness package v9.0 (`127.0.0.1:4201`).

Physical & security boundary:
- Runs strictly out-of-process from TradingBoard core (`:4200`, 0 LLM).
- Holds ONLY `TB_AGENT_TOKEN` and `DEEPSEEK_API_KEY` (or `DEEPSEEK_KEY_FILE`).
- NEVER reads `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or SQLite directly.
- Exposes 7 lean routes: `GET /ai/health`, `GET /ai/synthesize`, `GET /ai/research-inbox`,
  `POST /ai/chat`, `POST /ai/actions/{id}/confirm`, `POST /ai/actions/{id}/cancel`,
  `GET /ai/jobs/{id}`.
"""

from __future__ import annotations

__all__ = [
    "action_store",
    "context_pack",
    "deepseek_client",
    "server",
    "tb_client",
    "tool_harness",
]
