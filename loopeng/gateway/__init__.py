"""Model gateway — the single, provider-agnostic entry point to every AI model.

Agents call `Gateway.complete(model_alias, ...)` with an alias defined in
config/litellm.yaml. Which provider (Claude/GPT/Gemini/local) actually answers
is decided by config, never by code (requirements 1 & 2).
"""

from .base import Gateway
from .openai_compatible import OpenAICompatibleGateway, build_gateway

__all__ = ["Gateway", "OpenAICompatibleGateway", "build_gateway"]
