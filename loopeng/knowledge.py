"""Knowledge graph — the platform's "brain" (item 9).

A single queryable graph over EVERYTHING the platform knows: projects, tasks,
their dependencies, the agents that worked them, the models behind those
agents, produced artifacts, and project memory. Inspired by the reference
repos the user gave (Obsidian's backlink-driven vault graph, Graphify's
labelled property graph): typed nodes, typed edges, bidirectional traversal,
and full-text search across node content.

Design notes
------------
* **Derived, not stored.** The graph is projected on demand from the existing
  sources of truth (SQLite task store, project configs, memory spine, output
  dirs, trace log). There is no second database to fall out of sync — the
  cost is a rebuild per request, which is milliseconds at this scale.
* **Obsidian-style linking.** `[[wikilinks]]` inside project memory become
  real edges, so the memory spine behaves like a vault: mention a task id or
  project name and the graph connects them.
* **Dependency edges.** A task that references another task's id (`#10000007`
  or `10000007`) in its description gets a `depends_on` edge, which is what
  makes "task dependencies" in the brief actually visible.
* **CEO reach.** `neighborhood()` and `search()` are what the CEO agent calls
  to answer questions about the platform, and `stats()` is the summary. The
  CEO's existing write tools remain the mutation path — the graph is the
  read/observability surface over the same service layer, not a second way to
  mutate state.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

_WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")
_TASKREF = re.compile(r"#?(\d{8})")

# Node kinds and their display colours (the UI reads these so the palette
# lives in one place).
KINDS = {
    "project":  "#7c5cff",
    "task":     "#2f9e6e",
    "agent":    "#e0803a",
    "model":    "#3a7fe0",
    "artifact": "#8a8f98",
    "memory":   "#c94f7c",
    "note":     "#c9a94f",
}


class KnowledgeGraph:
    """Projects the whole platform into one typed property graph."""

    def __init__(self, cfg, store):
        self._cfg = cfg
        self._store = store
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []

    # ---- construction ----------------------------------------------------

    def _node(self, nid: str, kind: str, label: str, **props) -> str:
        if nid not in self.nodes:
            self.nodes[nid] = {"id": nid, "kind": kind, "label": label,
                               "color": KINDS.get(kind, "#888"), **props}
        else:
            self.nodes[nid].update({k: v for k, v in props.items() if v})
        return nid

    def _edge(self, src: str, dst: str, rel: str) -> None:
        if src == dst or src not in self.nodes or dst not in self.nodes:
            return
        key = (src, dst, rel)
        if key not in self._seen:
            self._seen.add(key)
            self.edges.append({"from": src, "to": dst, "rel": rel})

    def build(self) -> "KnowledgeGraph":
        self._seen: set[tuple] = set()
        cfg = self._cfg

        # --- projects, and the models behind them --------------------------
        projects = list(getattr(cfg, "projects", {}).values())
        for p in projects:
            pid = self._node(f"project:{p.id}", "project", p.id,
                             detail=getattr(p, "repo", "") or "greenfield",
                             approval_mode=getattr(p, "approval_mode", ""))
            for role, model in (("leader", getattr(p, "leader", "")),
                                ("worker", getattr(p, "worker", ""))):
                if not model:
                    continue
                aid = self._node(f"agent:{p.id}:{role}", "agent",
                                 f"{role.title()} ({p.id})", role=role)
                mid = self._node(f"model:{model}", "model", model)
                self._edge(pid, aid, "employs")
                self._edge(aid, mid, "runs_on")

        # --- tasks ----------------------------------------------------------
        tasks = self._store.all()
        by_num: dict[str, str] = {}
        for t in tasks:
            tid = self._node(
                f"task:{t.id}", "task", getattr(t, "display_id", t.id),
                status=t.status, stage=t.stage, agent=t.agent,
                detail=t.description[:200], project=t.project_id,
                updated_at=t.updated_at)
            by_num[str(t.id).lstrip("#")] = tid
            pid = f"project:{t.project_id}"
            if pid in self.nodes:
                self._edge(pid, tid, "owns")
            # which agent is/was on it
            if t.agent in ("leader", "worker"):
                aid = f"agent:{t.project_id}:{t.agent}"
                if aid in self.nodes:
                    self._edge(aid, tid, "works_on")
            # artifacts
            try:
                base = cfg.paths.outputs / t.project_id / t.id
                if base.exists():
                    for f in sorted(base.rglob("*"))[:50]:
                        if f.is_file():
                            rel = f.relative_to(base).as_posix()
                            fid = self._node(f"artifact:{t.id}:{rel}",
                                             "artifact", rel)
                            self._edge(tid, fid, "produced")
            except Exception:
                pass

        # --- task dependencies (a task naming another task's number) -------
        for t in tasks:
            src = f"task:{t.id}"
            own = str(t.id).lstrip("#")
            for m in _TASKREF.finditer(t.description or ""):
                num = m.group(1)
                if num != own and num in by_num:
                    self._edge(src, by_num[num], "depends_on")

        # --- project memory, Obsidian-style --------------------------------
        for p in projects:
            try:
                from .memory import ProjectMemory
                # ProjectMemory takes the memory DIRECTORY, not the config.
                text = ProjectMemory(cfg.paths.home / "memory", p.id).read() or ""
            except Exception:
                text = ""
            if not text.strip():
                continue
            mid = self._node(f"memory:{p.id}", "memory", f"{p.id} memory",
                             detail=text[:400], size=len(text))
            self._edge(f"project:{p.id}", mid, "remembers")
            # [[wikilinks]] -> notes / existing nodes
            for m in _WIKILINK.finditer(text):
                target = m.group(1).strip()
                num = target.lstrip("#")
                if num in by_num:
                    self._edge(mid, by_num[num], "mentions")
                elif f"project:{target}" in self.nodes:
                    self._edge(mid, f"project:{target}", "mentions")
                else:
                    nid = self._node(f"note:{target}", "note", target)
                    self._edge(mid, nid, "mentions")
            # bare task refs in memory also link
            for m in _TASKREF.finditer(text):
                if m.group(1) in by_num:
                    self._edge(mid, by_num[m.group(1)], "mentions")

        return self

    # ---- queries ---------------------------------------------------------

    def to_dict(self) -> dict:
        counts: dict[str, int] = {}
        for n in self.nodes.values():
            counts[n["kind"]] = counts.get(n["kind"], 0) + 1
        rels: dict[str, int] = {}
        for e in self.edges:
            rels[e["rel"]] = rels.get(e["rel"], 0) + 1
        return {
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
            "counts": counts,
            "relations": rels,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "kinds": KINDS,
            "generated_at": time.time(),
        }

    def neighborhood(self, node_id: str, depth: int = 1) -> dict:
        """Sub-graph within `depth` hops of a node, traversed BOTH ways.

        Bidirectional on purpose: Obsidian's value is backlinks — "what points
        at this" matters as much as "what this points at".
        """
        if node_id not in self.nodes:
            return {"nodes": [], "edges": [], "error": f"no node {node_id}"}
        keep = {node_id}
        frontier = {node_id}
        for _ in range(max(1, min(depth, 4))):
            nxt: set[str] = set()
            for e in self.edges:
                if e["from"] in frontier:
                    nxt.add(e["to"])
                if e["to"] in frontier:
                    nxt.add(e["from"])
            nxt -= keep
            keep |= nxt
            frontier = nxt
            if not frontier:
                break
        return {
            "root": node_id,
            "nodes": [n for nid, n in self.nodes.items() if nid in keep],
            "edges": [e for e in self.edges
                      if e["from"] in keep and e["to"] in keep],
        }

    def search(self, query: str, limit: int = 30) -> list[dict]:
        """Case-insensitive search across labels and node detail."""
        q = (query or "").strip().lower()
        if not q:
            return []
        hits = []
        for n in self.nodes.values():
            hay = f"{n.get('label','')} {n.get('detail','')}".lower()
            if q in hay:
                score = (0 if q in str(n.get("label", "")).lower() else 1)
                hits.append((score, n))
        hits.sort(key=lambda x: x[0])
        return [n for _s, n in hits[:limit]]

    def stats(self) -> dict:
        d = self.to_dict()
        blocked = [n for n in self.nodes.values()
                   if n["kind"] == "task" and n.get("status") == "needs_input"]
        active = [n for n in self.nodes.values()
                  if n["kind"] == "task"
                  and n.get("status") not in ("published", "failed", "blocked",
                                              "pending", "needs_input")]
        orphans = self._orphans()
        return {
            "node_count": d["node_count"],
            "edge_count": d["edge_count"],
            "by_kind": d["counts"],
            "by_relation": d["relations"],
            "tasks_needing_input": [n["label"] for n in blocked],
            "tasks_in_flight": [n["label"] for n in active],
            "orphan_nodes": orphans[:20],
            "orphan_count": len(orphans),
        }

    def _orphans(self) -> list[str]:
        linked = set()
        for e in self.edges:
            linked.add(e["from"])
            linked.add(e["to"])
        return [n["label"] for nid, n in self.nodes.items() if nid not in linked]


def build(cfg, store) -> KnowledgeGraph:
    return KnowledgeGraph(cfg, store).build()
