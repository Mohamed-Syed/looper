"""Pluggable memory backbone for the platform.

Replaces the single markdown spine with a layered, provider-agnostic memory
system:

  1. Primary store  — Mem0 (https://mem0.ai) when `mem0ai` is installed and a
     MEM0_API_KEY / MEM0_HOST is configured. Mem0 provides extraction,
     dedup, and a built-in knowledge GRAPH (linked entities) which the web
     console's graph view consumes directly.
  2. Fallback store — the original per-project markdown spine
     (loopeng.memory.ProjectMemory), always available, zero-dependency.

The class degrades gracefully: if Mem0 is unavailable it logs once and uses the
markdown store, so the platform never hard-fails on memory.

Document ingestion (PDF/TXT/MD/DOCX) for the assistant chatbox funnels through
`add_document`, which chunks text and stores each chunk as a memory with a
`source` metadata tag for later retrieval.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Optional

from . import memory as _markdown

try:  # optional heavy dependency
    from mem0 import Memory as _Mem0  # type: ignore
    _HAS_MEM0 = True
except Exception:  # noqa: BLE001
    _Mem0 = None
    _HAS_MEM0 = False


class MemoryBackbone:
    """Unified memory interface used by the engine, assistant chat, and graph."""

    def __init__(self, base_dir: Path, agent_id: str = "looper",
                 mem0_config: Optional[dict] = None):
        self._dir = Path(base_dir)
        self._agent_id = agent_id
        self._markdown = _markdown.ProjectMemory(self._dir, agent_id)
        self._mem0: Any = None
        self._using_mem0 = False

        if _HAS_MEM0 and (os.environ.get("MEM0_API_KEY") or os.environ.get("MEM0_HOST")):
            try:
                cfg = mem0_config or {}
                if os.environ.get("MEM0_API_KEY") and not os.environ.get("MEM0_HOST"):
                    # Cloud Mem0 — pass the key.
                    cfg.setdefault("api_key", os.environ["MEM0_API_KEY"])
                self._mem0 = _Mem0(**cfg) if cfg else _Mem0()
                self._using_mem0 = True
            except Exception as exc:  # noqa: BLE001
                # Never let memory break the platform.
                self._mem0 = None
                self._using_mem0 = False
                print(f"[memory] Mem0 unavailable, using markdown spine: {exc}")

    # -- introspection -------------------------------------------------------
    @property
    def backend(self) -> str:
        return "mem0" if self._using_mem0 else "markdown"

    def status(self) -> dict:
        return {
            "backend": self.backend,
            "mem0_available": _HAS_MEM0,
            "mem0_configured": bool(os.environ.get("MEM0_API_KEY") or os.environ.get("MEM0_HOST")),
        }

    # -- writes --------------------------------------------------------------
    def add(self, text: str, *, user_id: str = "platform",
            metadata: Optional[dict] = None) -> Any:
        """Add a free-form memory (fact, note, decision)."""
        md = dict(metadata or {})
        md.setdefault("agent_id", self._agent_id)
        if self._using_mem0 and self._mem0 is not None:
            return self._mem0.add(
                messages=[{"role": "user", "content": text}],
                user_id=user_id, agent_id=self._agent_id, metadata=md)
        # markdown fallback keeps a timestamped line
        self._markdown.append(user_id, "memory", text[:120])
        return None

    def add_document(self, text: str, *, source: str,
                     user_id: str = "platform",
                     chunk_chars: int = 1500) -> int:
        """Chunk `text` and store each chunk as a memory tagged with `source`.

        Returns the number of chunks stored. Used by the assistant chatbox's
        document-upload feature so the assistant can retrieve uploaded docs.
        """
        chunks = [text[i:i + chunk_chars] for i in range(0, len(text), chunk_chars)] or [text]
        for i, chunk in enumerate(chunks):
            self.add(
                f"[doc:{source} part {i+1}/{len(chunks)}]\n{chunk}",
                user_id=user_id,
                metadata={"source": source, "chunk": i, "kind": "document"},
            )
        return len(chunks)

    def record_task(self, task_id: str, status: str, description: str,
                    outcome: str = "") -> None:
        """Append a task lifecycle entry (the loop-engineering memory spine)."""
        self._markdown.append(task_id, status, description, outcome)
        # Also surface a Mem0 fact so the assistant can answer "what did we build?"
        if self._using_mem0:
            try:
                self.add(f"Task {task_id} [{status}]: {description} — {outcome[:120]}",
                         user_id="platform", metadata={"kind": "task", "task_id": task_id})
            except Exception:  # noqa: BLE001
                pass

    # -- reads ---------------------------------------------------------------
    def search(self, query: str, *, user_id: str = "platform",
               limit: int = 8) -> list[dict]:
        """Semantic search across memory. Falls back to markdown grep."""
        if self._using_mem0 and self._mem0 is not None:
            try:
                res = self._mem0.search(query=query, user_id=user_id, limit=limit)
                if isinstance(res, dict):
                    res = res.get("results", [])
                return [{"memory": r.get("memory", ""), "score": r.get("score", 0.0),
                         "source": (r.get("metadata") or {}).get("source", "")}
                        for r in res]
            except Exception:  # noqa: BLE001
                pass
        # markdown fallback: naive substring match over the spine
        body = self._markdown.read()
        hits = [ln for ln in body.splitlines() if query.lower() in ln.lower()]
        return [{"memory": ln, "score": 1.0, "source": "markdown"} for ln in hits[:limit]]

    def all(self, *, user_id: str = "platform", limit: int = 50) -> list[dict]:
        if self._using_mem0 and self._mem0 is not None:
            try:
                res = self._mem0.get_all(user_id=user_id) if hasattr(self._mem0, "get_all") else []
                if isinstance(res, dict):
                    res = res.get("results", [])
                return [{"memory": r.get("memory", ""), "id": r.get("id", "")} for r in res[:limit]]
            except Exception:  # noqa: BLE001
                pass
        body = self._markdown.read()
        return [{"memory": ln, "id": ""} for ln in body.splitlines() if ln.startswith("- ")][-limit:]

    # -- graph export (for the web console graph view) -----------------------
    def graph(self) -> dict:
        """Return a node/edge graph of memory + platform entities.

        If Mem0 is active we surface its entity graph when available;
        otherwise we synthesize a small graph from the markdown spine.
        """
        if self._using_mem0 and self._mem0 is not None:
            try:
                if hasattr(self._mem0, "get_all_graph"):
                    g = self._mem0.get_all_graph(user_id="platform")
                    if g:
                        return g
            except Exception:  # noqa: BLE001
                pass
        # Synthesized fallback graph from recent spine entries.
        nodes, edges = [], []
        body = self._markdown.read()
        for i, ln in enumerate(body.splitlines()):
            if not ln.startswith("- "):
                continue
            nodes.append({"id": f"m{i}", "label": ln[2:][:60], "type": "memory"})
        for i in range(1, len(nodes)):
            edges.append({"source": nodes[i - 1]["id"], "target": nodes[i]["id"]})
        return {"nodes": nodes, "edges": edges}

    def platform_graph(self) -> dict:
        """Full knowledge/agent graph of the platform for the graphify view.

        Layout (every edge is a real relationship):
          assistant (GPT-OSS-120b)
            └─ uses ─> Gateway (LiteLLM)
                             ├─ exposes ─> every model alias (from litellm.yaml)
          Project
            ├─ led by ─> its leader model alias
            ├─ built by ─> its worker model alias
            └─ contains ─> its tasks
          Task ─ runs on ─> the worker model alias (for in-flight) / status node
          Memory spine entries ─ owned by ─> assistant

        Degrades gracefully if it can't reach the DB/config.
        """
        nodes, edges = [], []
        try:
            from loopeng.config import load as _load
            cfg = _load()
            if not cfg:
                return {"nodes": nodes, "edges": edges}

            # --- assistant + gateway -------------------------------------------------
            nodes.append({"id": "assistant",
                          "label": "Assistant (GPT-OSS-120b)", "type": "agent"})
            nodes.append({"id": "gateway", "label": "Gateway (LiteLLM)",
                          "type": "agent"})
            edges.append({"source": "assistant", "target": "gateway"})

            # --- model aliases (from the single source of truth: litellm.yaml) --
            model_ids: set[str] = set()
            from pathlib import Path as _P
            litellm = _P(__file__).resolve().parent.parent.parent / "config" / "litellm.yaml"
            try:
                import yaml
                data = yaml.safe_load(litellm.read_text(encoding="utf-8")) or {}
                for m in data.get("model_list", []):
                    alias = m.get("model_name")
                    if not alias:
                        continue
                    mid = f"model:{alias}"
                    if mid in model_ids:
                        continue
                    model_ids.add(mid)
                    params = m.get("litellm_params", {}) or {}
                    nodes.append({"id": mid, "label": f"Model: {alias}",
                                  "type": "model"})
                    edges.append({"source": "gateway", "target": mid})
            except Exception:  # noqa: BLE001
                pass

            # --- projects + leaders/workers -----------------------------------------
            for pid, p in cfg.projects.items():
                proj_id = f"proj:{pid}"
                nodes.append({"id": proj_id, "label": f"Project: {p.name}",
                              "type": "project"})
                edges.append({"source": "assistant", "target": proj_id})
                for role, alias in (("led by", p.leader), ("built by", p.worker)):
                    mid = f"model:{alias}"
                    if mid not in model_ids:
                        model_ids.add(mid)
                        nodes.append({"id": mid, "label": f"Model: {alias}",
                                      "type": "model"})
                        edges.append({"source": "gateway", "target": mid})
                    edges.append({"source": proj_id, "target": mid,
                                  "_label": role})

            # --- tasks ---------------------------------------------------------------
            try:
                from loopeng.state import Store
                store = Store(cfg.paths.db)
                store.init()
                for t in store.all()[:50]:
                    tid = f"task:{t.id}"
                    nodes.append({"id": tid,
                                  "label": f"Task: {t.description[:24]}",
                                  "type": "task"})
                    edges.append({"source": f"proj:{t.project_id}", "target": tid})
                    # in-flight tasks show which model is acting; otherwise status
                    if t.status in ("planning", "working", "verifying",
                                    "securing", "reviewing"):
                        proj = cfg.project(t.project_id)
                        acting = proj.worker if t.status in (
                            "working", "verifying", "securing") else proj.leader
                        mid = f"model:{acting}"
                        if mid not in model_ids:
                            model_ids.add(mid)
                            nodes.append({"id": mid, "label": f"Model: {acting}",
                                          "type": "model"})
                            edges.append({"source": "gateway", "target": mid})
                        edges.append({"source": tid, "target": mid})
            except Exception:  # noqa: BLE001
                pass

            # --- memory spine -> assistant -----------------------------------------
            body = self._markdown.read()
            for i, ln in enumerate(body.splitlines()):
                if not ln.startswith("- "):
                    continue
                mid = f"mem:{i}"
                nodes.append({"id": mid, "label": ln[2:][:40], "type": "memory"})
                edges.append({"source": "assistant", "target": mid})
        except Exception:  # noqa: BLE001
            pass
        return {"nodes": nodes, "edges": edges}
