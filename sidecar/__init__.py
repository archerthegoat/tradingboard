"""Isolated DeepSeek Sidecar AI Desk package (`127.0.0.1:4201`).

Physical & security boundary:
- Runs strictly out-of-process from TradingBoard core (`:4200`, 0 LLM).
- Holds ONLY `TB_AGENT_TOKEN`, `DEEPSEEK_API_KEY` (or `DEEPSEEK_KEY_FILE`), and an optional
  read-only percentage-only `TB_PRIVATE_HOLDINGS_FILE`.
- NEVER reads `TB_HUMAN_TOKEN`, `TB_WRITE_TOKEN`, `GITHUB_TOKEN`, or SQLite directly.
- Exposes read-only GET endpoints only (`/ai/health`, `/ai/morning-brief`, `/ai/synthesize`,
  `/ai/research-inbox`).
"""

from __future__ import annotations

__all__ = [
    "context_pack",
    "deepseek_client",
    "holdings_overlay",
    "server",
]
