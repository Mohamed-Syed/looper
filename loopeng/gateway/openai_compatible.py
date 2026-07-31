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
                text = data["choices"][0]["message"]["content"] or ""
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

    async def aclose(self) -> None:
        await self._client.aclose()


def build_gateway(cfg: GatewayCfg) -> Gateway:
    return OpenAICompatibleGateway(cfg)
