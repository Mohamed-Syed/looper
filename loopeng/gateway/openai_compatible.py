"""OpenAI-compatible gateway implementation.

Talks to the LiteLLM proxy (or any OpenAI-compatible endpoint) over HTTP. The
proxy owns provider routing, fallbacks, keys and cost tracking — this client
stays a thin, stable adapter so the app never depends on a vendor SDK.
"""

from __future__ import annotations

import httpx

from ..config import GatewayCfg
from ..observability import trace
from .base import Gateway


class GatewayError(RuntimeError):
    pass


class OpenAICompatibleGateway(Gateway):
    def __init__(self, cfg: GatewayCfg):
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=cfg.base_url,
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            timeout=httpx.Timeout(cfg.timeout_s, connect=30),
        )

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
        for attempt in range(self._cfg.max_retries + 1):
            try:
                resp = await self._client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                # gpt-oss / reasoning models return their answer in
                # `reasoning_content` while `content` is null until reasoning
                # finishes. Prefer `content`, fall back to `reasoning_content`,
                # then to an empty string so a reasoning model is usable as a
                # leader/worker instead of crashing on `None`.
                msg = data["choices"][0]["message"]
                text = msg.get("content") or msg.get("reasoning_content") or ""
                usage = data.get("usage", {})
                trace("gateway.complete", model=model,
                      served_by=data.get("model", model),
                      prompt_tokens=usage.get("prompt_tokens"),
                      completion_tokens=usage.get("completion_tokens"))
                return text
            except (httpx.HTTPError, KeyError, IndexError) as exc:
                last_exc = exc
                trace("gateway.error", model=model, attempt=attempt,
                      error=f"{type(exc).__name__}: {exc}")
        raise GatewayError(
            f"gateway call for model '{model}' failed after "
            f"{self._cfg.max_retries + 1} attempts: {last_exc}")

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
        for attempt in range(self._cfg.max_retries + 1):
            try:
                resp = await self._client.post("/chat/completions", json=payload)
                resp.raise_for_status()
                data = resp.json()
                choice = data["choices"][0]
                msg = dict(choice["message"])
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
            except (httpx.HTTPError, KeyError, IndexError) as exc:
                last_exc = exc
                trace("gateway.error", model=model, attempt=attempt,
                      error=f"{type(exc).__name__}: {exc}")
        raise GatewayError(
            f"gateway tool-call for model '{model}' failed after "
            f"{self._cfg.max_retries + 1} attempts: {last_exc}")

    async def aclose(self) -> None:
        await self._client.aclose()


def build_gateway(cfg: GatewayCfg) -> Gateway:
    return OpenAICompatibleGateway(cfg)
