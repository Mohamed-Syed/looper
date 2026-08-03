"""Provider registry — the single source of truth for every AI provider.

This module makes the platform provider-agnostic: every vendor (Claude,
OpenAI, Gemini, OpenRouter, DeepSeek, Moonshot, Zhipu/GLM, Qwen, HuggingFace,
and other Chinese AI platforms such as Baichuan, MiniMax, StepFun, etc.) is
described here ONCE, with its API base URL and the environment variable that
holds its API key. No provider SDK is imported; everything goes through the
LiteLLM gateway over HTTP (see loopeng.gateway).

Adding a provider is a data change here + an entry in config/litellm.yaml —
no application code changes elsewhere.

NOTE on GPT-OSS-120b: OpenAI's open-weight "gpt-oss-120b" is NOT an OpenAI
hosted API endpoint. It is served through third parties. The recommended
integration is OpenRouter (openrouter/openai/gpt-oss-120b), which is what the
'assistant' leader below uses. To run it self-hosted instead, point a LiteLLM
entry at your vLLM/Ollama endpoint.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

# Provider identifiers used throughout the platform.
PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_GOOGLE = "google"
PROVIDER_OPENROUTER = "openrouter"
PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_MOONSHOT = "moonshot"          # Moonshot AI (Kimi)
PROVIDER_ZHIPU = "zhipu"               # Zhipu AI (GLM)
PROVIDER_QWEN = "qwen"                 # Alibaba Qwen (DashScope)
PROVIDER_HUGGINGFACE = "huggingface"   # HF Inference / TGI
PROVIDER_BAICHUAN = "baichuan"
PROVIDER_MINIMAX = "minimax"
PROVIDER_STEPFUN = "stepfun"
PROVIDER_OLLAMA = "ollama"              # local, offline
PROVIDER_NOUS = "nous"                 # Nous (hosts the hy3 free model)
PROVIDER_LITELLM = "litellm"           # generic OpenAI-compatible gateway


@dataclass(frozen=True)
class Provider:
    """Static description of an AI provider integration."""
    id: str
    label: str
    # Base URL for the OpenAI-compatible / provider API. Empty for providers
    # that the LiteLLM gateway maps internally (e.g. anthropic via LiteLLM).
    api_base: str = ""
    # Environment variable that holds this provider's API key.
    env_key: str = ""
    # Whether the key is required for the provider to function.
    requires_key: bool = True
    # Human hint shown in the UI when the key is missing.
    hint: str = ""
    # True for providers that run fully offline / locally.
    local: bool = False
    # Example model ids the user can pick (kept current as of 2026).
    example_models: tuple[str, ...] = field(default_factory=tuple)
    # The LiteLLM provider prefix used when building a model string
    # (e.g. "openrouter/openai/gpt-oss-120b"). None => use api_base directly.
    litellm_prefix: Optional[str] = None
    # Region/notes for Chinese platforms.
    notes: str = ""


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
PROVIDERS: dict[str, Provider] = {
    PROVIDER_OPENAI: Provider(
        id=PROVIDER_OPENAI, label="OpenAI",
        api_base="https://api.openai.com/v1",
        env_key="OPENAI_API_KEY",
        hint="Get a key at https://platform.openai.com/api-keys",
        example_models=("gpt-4o", "gpt-4o-mini", "o3-mini", "gpt-oss-120b (self/OpenRouter)"),
        litellm_prefix="openai",
    ),
    PROVIDER_ANTHROPIC: Provider(
        id=PROVIDER_ANTHROPIC, label="Claude (Anthropic)",
        api_base="https://api.anthropic.com",
        env_key="ANTHROPIC_API_KEY",
        hint="Get a key at https://console.anthropic.com/settings/keys",
        example_models=("claude-opus-4", "claude-sonnet-4", "claude-3-5-haiku"),
        litellm_prefix="anthropic",
    ),
    PROVIDER_GOOGLE: Provider(
        id=PROVIDER_GOOGLE, label="Google Gemini",
        api_base="https://generativelanguage.googleapis.com",
        env_key="GEMINI_API_KEY",
        hint="Get a key at https://aistudio.google.com/apikey",
        example_models=("gemini-2.0-pro", "gemini-2.0-flash", "gemini-1.5-flash"),
        litellm_prefix="gemini",
    ),
    PROVIDER_OPENROUTER: Provider(
        id=PROVIDER_OPENROUTER, label="OpenRouter",
        api_base="https://openrouter.ai/api/v1",
        env_key="OPENROUTER_API_KEY",
        hint="Get a key at https://openrouter.ai/keys — covers GPT-OSS, Claude, "
             "Llama, Qwen, DeepSeek, Mistral and hundreds more via one key.",
        example_models=(
            "openai/gpt-oss-120b", "anthropic/claude-opus-4", "meta-llama/llama-3.3-70b-instruct",
            "qwen/qwen3-235b-a22b", "deepseek/deepseek-r1",
        ),
        litellm_prefix="openrouter",
        notes="Unified gateway: one key reaches most open + closed models.",
    ),
    PROVIDER_DEEPSEEK: Provider(
        id=PROVIDER_DEEPSEEK, label="DeepSeek",
        api_base="https://api.deepseek.com",
        env_key="DEEPSEEK_API_KEY",
        hint="Get a key at https://platform.deepseek.com",
        example_models=("deepseek-chat", "deepseek-reasoner"),
        litellm_prefix="deepseek",
    ),
    PROVIDER_MOONSHOT: Provider(
        id=PROVIDER_MOONSHOT, label="Moonshot (Kimi)",
        api_base="https://api.moonshot.cn/v1",
        env_key="MOONSHOT_API_KEY",
        hint="Get a key at https://platform.moonshot.cn",
        example_models=("moonshot-v1-8k", "kimi-k2"),
        litellm_prefix="moonshot",
        notes="Chinese platform (Kimi).",
    ),
    PROVIDER_ZHIPU: Provider(
        id=PROVIDER_ZHIPU, label="Zhipu AI (GLM)",
        api_base="https://open.bigmodel.cn/api/paas/v4",
        env_key="ZHIPU_API_KEY",
        hint="Get a key at https://open.bigmodel.cn",
        example_models=("glm-4-plus", "glm-4-air", "glm-4-flash"),
        litellm_prefix="zhipu",
        notes="Chinese platform.",
    ),
    PROVIDER_QWEN: Provider(
        id=PROVIDER_QWEN, label="Qwen (DashScope)",
        api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
        env_key="DASHSCOPE_API_KEY",
        hint="Get a key at https://dashscope.console.aliyun.com",
        example_models=("qwen-max", "qwen-plus", "qwen3-235b-a22b"),
        litellm_prefix="openai",  # DashScope exposes an OpenAI-compatible endpoint
        notes="Alibaba Qwen. Uses an OpenAI-compatible base URL.",
    ),
    PROVIDER_HUGGINGFACE: Provider(
        id=PROVIDER_HUGGINGFACE, label="HuggingFace",
        api_base="https://api-inference.huggingface.co/models",
        env_key="HF_API_KEY",
        hint="Get a token at https://huggingface.co/settings/tokens",
        example_models=("meta-llama/Llama-3.3-70B-Instruct", "Qwen/Qwen2.5-Coder-32B"),
        litellm_prefix="huggingface",
        notes="Hosted inference + self-hosted TGI/vLLM.",
    ),
    PROVIDER_BAICHUAN: Provider(
        id=PROVIDER_BAICHUAN, label="Baichuan",
        api_base="https://api.baichuan-ai.com/v1",
        env_key="BAICHUAN_API_KEY",
        hint="Get a key at https://platform.baichuan-ai.com",
        example_models=("baichuan4", "baichuan3-turbo"),
        litellm_prefix="openai",
        notes="Chinese platform.",
    ),
    PROVIDER_MINIMAX: Provider(
        id=PROVIDER_MINIMAX, label="MiniMax",
        api_base="https://api.minimax.chat/v1",
        env_key="MINIMAX_API_KEY",
        hint="Get a key at https://www.minimax.chat",
        example_models=("abab6.5-chat", "MiniMax-Text-01"),
        litellm_prefix="openai",
        notes="Chinese platform.",
    ),
    PROVIDER_STEPFUN: Provider(
        id=PROVIDER_STEPFUN, label="StepFun",
        api_base="https://api.stepfun.com/v1",
        env_key="STEPFUN_API_KEY",
        hint="Get a key at https://platform.stepfun.com",
        example_models=("step-1v", "step-2"),
        litellm_prefix="openai",
        notes="Chinese platform.",
    ),
    PROVIDER_OLLAMA: Provider(
        id=PROVIDER_OLLAMA, label="Ollama (local)",
        api_base="http://localhost:11434",
        env_key="",
        requires_key=False,
        local=True,
        hint="Runs offline on your machine. Optional — not required.",
        example_models=("qwen2.5-coder:7b", "llama3.1:8b"),
        litellm_prefix="ollama",
        notes="Local/offline. Disabled by default per user preference.",
    ),
    PROVIDER_NOUS: Provider(
        id=PROVIDER_NOUS, label="Nous (hy3 free model)",
        api_base=os.environ.get("NOUS_BASE_URL", "https://nous.ai/api/v1"),
        env_key="NOUS_API_KEY",
        hint="Set NOUS_API_KEY + NOUS_BASE_URL in .env to enable the hy3 worker.",
        example_models=("tencent/hy3:free", "hy3"),
        litellm_prefix="openai",  # Nous exposes an OpenAI-compatible endpoint
        notes="Hosts the free 'hy3' model the user requested as a worker.",
    ),
}

# Providers surfaced first in the UI / assistant setup.
RECOMMENDED_ORDER = [
    PROVIDER_OPENROUTER, PROVIDER_OPENAI, PROVIDER_ANTHROPIC, PROVIDER_GOOGLE,
    PROVIDER_DEEPSEEK, PROVIDER_MOONSHOT, PROVIDER_ZHIPU, PROVIDER_QWEN,
    PROVIDER_HUGGINGFACE, PROVIDER_BAICHUAN, PROVIDER_MINIMAX, PROVIDER_STEPFUN,
    PROVIDER_NOUS, PROVIDER_OLLAMA,
]


def get_provider(provider_id: str) -> Provider | None:
    return PROVIDERS.get(provider_id)


def list_providers() -> list[Provider]:
    """Return providers in recommended display order (unknown ids appended)."""
    known = [PROVIDERS[p] for p in RECOMMENDED_ORDER if p in PROVIDERS]
    extras = [p for p in PROVIDERS.values() if p.id not in RECOMMENDED_ORDER]
    return known + extras


def provider_status() -> list[dict]:
    """Secret-safe status: which providers have their key present in env."""
    out = []
    for p in list_providers():
        key_present = bool(p.env_key) and bool(os.environ.get(p.env_key))
        out.append({
            "id": p.id,
            "label": p.label,
            "requires_key": p.requires_key,
            "key_present": key_present,
            "local": p.local,
            "api_base": p.api_base,
            "example_models": list(p.example_models),
            "hint": p.hint,
            "notes": p.notes,
        })
    return out


def build_model_string(provider_id: str, model_name: str) -> str:
    """Build a LiteLLM-routable model string for a provider + model id.

    e.g. ("openrouter", "openai/gpt-oss-120b") -> "openrouter/openai/gpt-oss-120b"
         ("qwen", "qwen-max")                  -> "openai/qwen-max" (DashScope compat)
         ("ollama", "llama3.1:8b")             -> "ollama/llama3.1:8b"
    """
    p = PROVIDERS.get(provider_id)
    if not p:
        # Unknown provider: pass through verbatim.
        return model_name
    prefix = p.litellm_prefix
    if not prefix:
        return model_name
    # For providers that nest another provider's models (e.g. OpenRouter serves
    # "openai/gpt-oss-120b"), the model id legitimately contains a slash and we
    # MUST still apply the outer prefix. Only skip when the EXISTING first
    # segment already equals our prefix (true double-prefix).
    if "/" in model_name:
        first = model_name.split("/", 1)[0]
        if first == prefix:
            return model_name  # already correctly prefixed
        return f"{prefix}/{model_name}"
    return f"{prefix}/{model_name}"


# ---------------------------------------------------------------------------
# Well-known model aliases (the 'assistant' leader + worker presets)
# ---------------------------------------------------------------------------
# The assistant leader you asked for: OpenAI's open-weight GPT-OSS-120b,
# reached through OpenRouter (one key, no self-hosting required).
ASSISTANT_LEADER_ALIAS = "assistant-leader"          # alias used in litellm.yaml
ASSISTANT_LEADER_MODEL = "openrouter/openai/gpt-oss-120b"

# Worker preset (balanced coder). Override per project in config.
DEFAULT_WORKER_ALIAS = "coder-worker"
DEFAULT_WORKER_MODEL = "openrouter/qwen/qwen3-coder"  # strong, cheap, OpenRouter

# Built-in alias -> (provider_id, model_name) so the console can show friendly
# names and the gateway only ever sees the final routed string.
MODEL_PRESETS: dict[str, tuple[str, str]] = {
    ASSISTANT_LEADER_ALIAS: (PROVIDER_OPENROUTER, "openai/gpt-oss-120b"),
    DEFAULT_WORKER_ALIAS: (PROVIDER_OPENROUTER, "qwen/qwen3-coder"),
    "claude-leader": (PROVIDER_ANTHROPIC, "claude-opus-4"),
    "gpt-leader": (PROVIDER_OPENAI, "gpt-4o"),
    "gemini-leader": (PROVIDER_GOOGLE, "gemini-2.0-pro"),
    "deepseek-leader": (PROVIDER_DEEPSEEK, "deepseek-chat"),
}
