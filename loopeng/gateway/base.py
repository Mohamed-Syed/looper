"""Gateway interface — lets us swap the transport (LiteLLM proxy, a mock in
tests, a future in-process router) without touching any agent code.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod


class Gateway(ABC):
    @abstractmethod
    async def complete(self, model: str, system: str, user: str,
                       max_tokens: int = 4096, temperature: float = 0.2) -> str:
        """Return the assistant text for a single-turn chat completion."""

    async def aclose(self) -> None:  # optional cleanup
        return None


def extract_json(text: str) -> dict:
    """Parse a JSON object from a model reply, tolerating code fences and prose.

    Provider-agnostic: we can't rely on every model honoring a JSON response
    format, so leaders/reviewers ask for JSON and we parse defensively.
    """
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in reply: {text[:200]!r}")
    # strict=False tolerates literal newlines/tabs inside strings, which smaller
    # models frequently emit in multi-line instruction fields.
    return json.loads(text[start:end + 1], strict=False)
