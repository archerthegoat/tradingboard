"""Pure-stdlib OpenAI-compatible DeepSeek HTTP client (streaming, non-streaming & tool-calling).

Supports configurable DeepSeek endpoints & models via env vars (cleanly overridable for
DeepSeek V4 models):
- `DEEPSEEK_API_BASE` (default `https://api.deepseek.com`)
- `DEEPSEEK_FAST_MODEL` (default `deepseek-chat`)
- `DEEPSEEK_DEEP_MODEL` (default `deepseek-reasoner`)
- `DEEPSEEK_KEY_FILE` (preferred `chmod 600` secret file) or `DEEPSEEK_API_KEY`

Zero third-party dependencies (`urllib.request` only), `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_API_BASE = "https://api.deepseek.com"
DEFAULT_FAST_MODEL = "deepseek-chat"
DEFAULT_DEEP_MODEL = "deepseek-reasoner"
DEFAULT_TIMEOUT_SECONDS = 180.0


class DeepSeekConfigError(RuntimeError):
    """Raised when DeepSeek API key or endpoint configuration is missing or unsafe."""


class DeepSeekAPIError(RuntimeError):
    """Raised when the upstream DeepSeek API returns a transport or HTTP error."""


@dataclass(frozen=True)
class DeepSeekConfig:
    api_base: str
    fast_model: str
    deep_model: str
    api_key: str | None


@dataclass(frozen=True)
class ToolCall:
    """Structured OpenAI-compatible function tool call returned by DeepSeek."""

    id: str
    name: str
    arguments: str

    def parsed_arguments(self) -> dict[str, Any]:
        raw = self.arguments.strip()
        if not raw:
            return {}
        else:
            pass
        try:
            loaded = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"Tool {self.name!r} returned invalid JSON arguments: {exc}") from exc
        if isinstance(loaded, dict):
            return loaded
        else:
            raise ValueError(f"Tool {self.name!r} arguments must decode to a JSON object")

    def to_openai_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.arguments,
            },
        }


@dataclass(frozen=True)
class DeepSeekResponse:
    model: str
    content: str
    reasoning_content: str
    finish_reason: str | None
    usage: dict[str, Any]
    tool_calls: tuple[ToolCall, ...] = ()


def resolve_deepseek_api_key(environ: dict[str, str] | None = None) -> str | None:
    """Resolve DeepSeek API key from `DEEPSEEK_KEY_FILE` (preferred) or `DEEPSEEK_API_KEY`."""
    env = os.environ if environ is None else environ
    key_file_raw = str(env.get("DEEPSEEK_KEY_FILE") or "").strip()
    if key_file_raw:
        key_path = Path(key_file_raw)
        if not key_path.is_file():
            raise DeepSeekConfigError("DEEPSEEK_KEY_FILE does not exist")
        else:
            pass
        try:
            lines = key_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise DeepSeekConfigError("Unable to read DEEPSEEK_KEY_FILE") from exc
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return stripped
            else:
                pass
        raise DeepSeekConfigError("DEEPSEEK_KEY_FILE is empty")
    else:
        pass

    raw_key = str(env.get("DEEPSEEK_API_KEY") or "").strip()
    if raw_key:
        return raw_key
    else:
        return None


def _validate_api_base(raw_base: str) -> str:
    cleaned = raw_base.strip().rstrip("/")
    if not cleaned:
        return DEFAULT_API_BASE
    else:
        pass
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if (scheme == "https" and bool(host)) or (
        scheme == "http" and host in ("127.0.0.1", "localhost", "::1")
    ):
        return cleaned
    else:
        raise DeepSeekConfigError("Unsafe DEEPSEEK_API_BASE: requires https:// or loopback http://")


def load_deepseek_config(environ: dict[str, str] | None = None) -> DeepSeekConfig:
    """Load DeepSeek endpoint, models, and optional API key from environment."""
    env = os.environ if environ is None else environ
    api_base = _validate_api_base(str(env.get("DEEPSEEK_API_BASE") or DEFAULT_API_BASE))
    fast_model = str(env.get("DEEPSEEK_FAST_MODEL") or DEFAULT_FAST_MODEL).strip()
    if not fast_model:
        fast_model = DEFAULT_FAST_MODEL
    else:
        pass
    deep_model = str(env.get("DEEPSEEK_DEEP_MODEL") or DEFAULT_DEEP_MODEL).strip()
    if not deep_model:
        deep_model = DEFAULT_DEEP_MODEL
    else:
        pass
    api_key = resolve_deepseek_api_key(dict(env))
    return DeepSeekConfig(
        api_base=api_base,
        fast_model=fast_model,
        deep_model=deep_model,
        api_key=api_key,
    )


def _completions_url(api_base: str) -> str:
    base = api_base.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    else:
        return f"{base}/v1/chat/completions"


def _parse_message_tool_calls(raw_tool_calls: Any) -> tuple[ToolCall, ...]:
    if not isinstance(raw_tool_calls, list):
        return ()
    else:
        pass
    parsed: list[ToolCall] = []
    for idx, item in enumerate(raw_tool_calls):
        if not isinstance(item, dict):
            continue
        else:
            pass
        fn = item.get("function")
        fn_dict = fn if isinstance(fn, dict) else {}
        name = str(fn_dict.get("name") or item.get("name") or "").strip()
        if not name:
            continue
        else:
            pass
        call_id = str(item.get("id") or f"call_{idx}").strip() or f"call_{idx}"
        raw_args = fn_dict.get("arguments")
        if raw_args is None:
            args_str = "{}"
        elif isinstance(raw_args, str):
            args_str = raw_args
        else:
            args_str = json.dumps(raw_args, ensure_ascii=False, separators=(",", ":"))
        parsed.append(ToolCall(id=call_id, name=name, arguments=args_str))
    return tuple(parsed)


class DeepSeekClient:
    """Minimal stdlib OpenAI-compatible DeepSeek client with injectable HTTP opener."""

    def __init__(
        self,
        config: DeepSeekConfig | None = None,
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.config = load_deepseek_config() if config is None else config
        self._opener = urllib.request.urlopen if opener is None else opener

    def is_configured(self) -> bool:
        return bool(self.config.api_key)

    def _require_key(self) -> str:
        if not self.config.api_key:
            raise DeepSeekConfigError(
                "DeepSeek API key not configured (set DEEPSEEK_KEY_FILE or DEEPSEEK_API_KEY)"
            )
        else:
            return self.config.api_key

    def _build_request(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str,
        stream: bool,
        temperature: float | None = None,
        max_tokens: int = 8192,
        response_format: dict[str, Any] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
    ) -> urllib.request.Request:
        api_key = self._require_key()
        body: dict[str, Any] = {
            "model": model,
            "messages": [dict(m) for m in messages],
            "stream": stream,
            "max_tokens": max(64, int(max_tokens)),
        }
        if temperature is not None:
            body["temperature"] = float(temperature)
        else:
            pass
        if response_format is not None:
            body["response_format"] = response_format
        else:
            pass
        if tools:
            body["tools"] = [dict(t) for t in tools]
            if tool_choice is not None:
                body["tool_choice"] = (
                    dict(tool_choice) if isinstance(tool_choice, Mapping) else str(tool_choice)
                )
            else:
                pass
        else:
            pass
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
            "User-Agent": "TradingBoard-Sidecar/8.0",
        }
        return urllib.request.Request(
            _completions_url(self.config.api_base),
            data=payload,
            headers=headers,
            method="POST",
        )

    def chat_complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 8192,
        response_format: dict[str, Any] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> DeepSeekResponse:
        """Execute a non-streaming chat completion request (with optional tool-calling)."""
        chosen_model = self.config.fast_model if model is None else model
        req = self._build_request(
            messages,
            model=chosen_model,
            stream=False,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            tools=tools,
            tool_choice=tool_choice,
        )
        try:
            with self._opener(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise DeepSeekAPIError(f"DeepSeek HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise DeepSeekAPIError(f"DeepSeek transport error: {exc}") from exc

        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except ValueError as exc:
            raise DeepSeekAPIError(f"DeepSeek returned invalid JSON: {exc}") from exc

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise DeepSeekAPIError("DeepSeek response missing choices")
        else:
            pass
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = str(message.get("content") or "")
        reasoning = str(message.get("reasoning_content") or "")
        tool_calls = _parse_message_tool_calls(message.get("tool_calls"))
        finish_reason = (
            str(first.get("finish_reason")) if first.get("finish_reason") is not None else None
        )
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        resp_model = str(data.get("model") or chosen_model)
        return DeepSeekResponse(
            model=resp_model,
            content=content,
            reasoning_content=reasoning,
            finish_reason=finish_reason,
            usage=usage,
            tool_calls=tool_calls,
        )

    def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 8192,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Iterator[dict[str, Any]]:
        """Stream OpenAI-compatible SSE chunks as structured events (with tool_calls support)."""
        chosen_model = self.config.fast_model if model is None else model
        req = self._build_request(
            messages,
            model=chosen_model,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
        )
        try:
            resp = self._opener(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise DeepSeekAPIError(f"DeepSeek stream HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise DeepSeekAPIError(f"DeepSeek stream transport error: {exc}") from exc

        last_finish_reason: str | None = None
        last_usage: dict[str, Any] = {}
        tool_accum: dict[int, dict[str, str]] = {}

        with resp:
            for raw_line in resp:
                line = (
                    raw_line.decode("utf-8", errors="replace")
                    if isinstance(raw_line, (bytes, bytearray))
                    else str(raw_line)
                ).strip()
                if not line or line.startswith(":"):
                    continue
                else:
                    pass
                if not line.startswith("data:"):
                    continue
                else:
                    pass
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                else:
                    pass
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                else:
                    pass
                if isinstance(chunk.get("usage"), dict):
                    last_usage = chunk["usage"]
                else:
                    pass
                choices = chunk.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue
                else:
                    pass
                first = choices[0] if isinstance(choices[0], dict) else {}
                if first.get("finish_reason") is not None:
                    last_finish_reason = str(first["finish_reason"])
                else:
                    pass
                delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
                reasoning_piece = delta.get("reasoning_content")
                if isinstance(reasoning_piece, str) and reasoning_piece:
                    yield {"type": "reasoning", "text": reasoning_piece}
                else:
                    pass
                content_piece = delta.get("content")
                if isinstance(content_piece, str) and content_piece:
                    yield {"type": "delta", "text": content_piece}
                else:
                    pass
                delta_tcs = delta.get("tool_calls")
                if isinstance(delta_tcs, list):
                    for pos, tc_delta in enumerate(delta_tcs):
                        if not isinstance(tc_delta, dict):
                            continue
                        else:
                            pass
                        raw_idx = tc_delta.get("index")
                        idx = (
                            int(raw_idx)
                            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool)
                            else pos
                        )
                        slot = tool_accum.setdefault(
                            idx,
                            {"id": f"call_{idx}", "name": "", "arguments": ""},
                        )
                        tc_id = tc_delta.get("id")
                        if isinstance(tc_id, str) and tc_id.strip():
                            slot["id"] = tc_id.strip()
                        else:
                            pass
                        fn_delta = tc_delta.get("function")
                        if isinstance(fn_delta, dict):
                            fn_name = fn_delta.get("name")
                            if isinstance(fn_name, str) and fn_name:
                                slot["name"] += fn_name
                            else:
                                pass
                            fn_args = fn_delta.get("arguments")
                            if isinstance(fn_args, str) and fn_args:
                                slot["arguments"] += fn_args
                            else:
                                pass
                        else:
                            pass
                else:
                    pass

        assembled_calls: list[ToolCall] = []
        for idx in sorted(tool_accum.keys()):
            slot = tool_accum[idx]
            name = slot["name"].strip()
            if name:
                assembled_calls.append(
                    ToolCall(
                        id=slot["id"],
                        name=name,
                        arguments=slot["arguments"] or "{}",
                    )
                )
            else:
                pass

        if assembled_calls:
            yield {"type": "tool_calls", "tool_calls": assembled_calls}
        else:
            pass

        yield {
            "type": "done",
            "finish_reason": last_finish_reason or ("tool_calls" if assembled_calls else "stop"),
            "usage": last_usage,
            "tool_calls": [tc.to_openai_dict() for tc in assembled_calls],
        }

    def chat_stream(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 8192,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | Mapping[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Iterator[dict[str, Any]]:
        """Alias of `stream_chat` for OpenAI-style tool-calling & dual-stage streaming."""
        return self.stream_chat(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            tool_choice=tool_choice,
            timeout=timeout,
        )
