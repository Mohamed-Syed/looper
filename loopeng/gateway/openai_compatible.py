"""OpenAI-compatible gateway implementation.

Talks to the LiteLLM proxy (or any OpenAI-compatible endpoint) over HTTP. The
proxy owns provider routing, fallbacks, keys and cost tracking — this client
stays a thin, stable adapter so the app never depends on a vendor SDK.
"""

from __future__ import annotations

import asyncio
import os
import random

import httpx

from ..config import GatewayCfg
from ..observability import trace
from .base import Gateway


class GatewayError(RuntimeError):
    pass


# 4xx statuses that are PERMANENT — retrying them just re-hammers a dead
# config (bad key, unknown model, invalid payload, exhausted credit balance).
# 429 (rate limit) and 5xx are transient and retried once client-side AND
# once gateway-side (RateLimitErrorRetries/InternalServerErrorRetries: 1) —
# bounded to 2 upstream calls, and worth it: bursts ride through.
_NON_RETRYABLE_STATUS = {400, 401, 402, 403, 404, 405, 422}


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code not in _NON_RETRYABLE_STATUS
    return True  # network errors / timeouts / transport issues: retry


async def _backoff(attempt: int) -> None:
    """Tiny exponential backoff + jitter so retries don't thundering-herd."""
    await asyncio.sleep(0.25 * (2 ** attempt) + random.uniform(0, 0.25))


class OpenAICompatibleGateway(Gateway):
    def __init__(self, cfg: GatewayCfg):
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=cfg.base_url,
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            timeout=httpx.Timeout(cfg.timeout_s, connect=30),
        )
        # Set on every complete()/chat_raw(): the upstream's finish_reason.
        # "length" means the reply was cut at the output cap — callers must
        # not treat it as complete output (truncated files fail verification
        # forever and the pipeline never knows why).
        self.last_finish_reason: str | None = None

    async def complete(self, model: str, system: str, user: str,
                       max_tokens: int = 4096, temperature: float = 0.2) -> str:
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        last_exc: Exception | None = None
        attempts_made = 0
        for attempt in range(self._cfg.max_retries + 1):
            attempts_made += 1
            try:
                resp = await self._client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                # gpt-oss / reasoning models return their answer in
                # `reasoning_content` while `content` is null until reasoning
                # finishes. Prefer `content`, fall back to `reasoning_content`,
                # then to an empty string so a reasoning model is usable as a
                # leader/worker instead of crashing on `None`.
                choice = data["choices"][0]
                msg = choice["message"]
                text = msg.get("content") or msg.get("reasoning_content") or ""
                self.last_finish_reason = choice.get("finish_reason")
                usage = data.get("usage", {})
                trace("gateway.complete", model=model,
                      served_by=data.get("model", model),
                      finish_reason=choice.get("finish_reason"),
                      prompt_tokens=usage.get("prompt_tokens"),
                      completion_tokens=usage.get("completion_tokens"))
                return text
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                last_exc = exc
                trace("gateway.error", model=model, attempt=attempt,
                      error=f"{type(exc).__name__}: {exc}")
                if not _retryable(exc):
                    break
                if attempt < self._cfg.max_retries:
                    await _backoff(attempt)
        raise GatewayError(
            f"gateway call for model '{model}' failed after "
            f"{attempts_made} attempt(s): {last_exc}")

    async def chat_raw(self, model: str, messages: list[dict],
                       tools: list[dict] | None = None,
                       tool_choice: str = "auto",
                       max_tokens: int = 4096,
                       temperature: float = 0.2) -> dict:
        """Full-fidelity chat call returning the raw assistant *message* dict.

        Unlike `complete()` (system+user -> str), this preserves the whole
        message list and surfaces `tool_calls`, which the CEO agent needs to
        actually execute operations rather than merely describe them. Verified
        against the local LiteLLM gateway: `assistant-leader`
        (openrouter/openai/gpt-oss-120b) returns native OpenAI-shaped
        `tool_calls` with `finish_reason="tool_calls"`.
        """
        payload: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        last_exc: Exception | None = None
        attempts_made = 0
        for attempt in range(self._cfg.max_retries + 1):
            attempts_made += 1
            try:
                resp = await self._client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]
                msg = dict(choice["message"])
                self.last_finish_reason = choice.get("finish_reason")
                # Same reasoning-model normalisation as complete(): gpt-oss
                # leaves `content` null while reasoning. Never return None —
                # downstream message lists must stay JSON-serialisable.
                if not msg.get("content"):
                    msg["content"] = msg.get("reasoning_content") or ""
                usage = data.get("usage", {})
                trace("gateway.chat_raw", model=model,
                      finish_reason=choice.get("finish_reason"),
                      tool_calls=len(msg.get("tool_calls") or []),
                      prompt_tokens=usage.get("prompt_tokens"),
                      completion_tokens=usage.get("completion_tokens"))
                return msg
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                last_exc = exc
                trace("gateway.error", model=model, attempt=attempt,
                      error=f"{type(exc).__name__}: {exc}")
                if not _retryable(exc):
                    break
                if attempt < self._cfg.max_retries:
                    await _backoff(attempt)
        raise GatewayError(
            f"gateway tool-call for model '{model}' failed after "
            f"{attempts_made} attempt(s): {last_exc}")

    async def transcribe_audio(self, filename: str, data: bytes) -> str:
        """Transcribe an audio blob via an OpenAI-compatible /audio/transcriptions
        endpoint, if the gateway exposes one (e.g. a Whisper model routed through
        the proxy). Raises GatewayError when the endpoint is missing/errors, so
        the caller can degrade to the browser-based SpeechRecognition path."""
        model = os.environ.get("STT_MODEL", "whisper-1")
        files = {"file": (filename or "audio.webm", data, "application/octet-stream")}
        last_exc: Exception | None = None
        attempts_made = 0
        for attempt in range(self._cfg.max_retries + 1):
            attempts_made += 1
            try:
                resp = await self._client.post(
                    "/audio/transcriptions",
                    data={"model": model, "response_format": "json"},
                    files=files)
                resp.raise_for_status()
                text = (resp.json().get("text") or "").strip()
                trace("gateway.transcribe", model=model, chars=len(text))
                return text
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                last_exc = exc
                trace("gateway.transcribe.error", model=model, attempt=attempt,
                      error=f"{type(exc).__name__}: {exc}")
                if not _retryable(exc):
                    break
                if attempt < self._cfg.max_retries:
                    await _backoff(attempt)
        raise GatewayError(
            f"transcription failed after {attempts_made} attempt(s): "
            f"{last_exc}")

    async def aclose(self) -> None:
        await self._client.aclose()


def build_gateway(cfg: GatewayCfg) -> Gateway:
    return OpenAICompatibleGateway(cfg)
