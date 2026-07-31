"""Observability — structured JSONL trace + readable stdout logging.

Free/OSS and dependency-light. In the dev phase this plus notifications is the
whole monitoring surface (Plan 2); the Grafana/Prometheus/Langfuse stack (also
free OSS) plugs in later without touching this module.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

log = logging.getLogger("loopeng")
_logs_dir: Path | None = None


def setup(logs_dir: Path) -> None:
    global _logs_dir
    _logs_dir = logs_dir
    # Windows consoles default to cp1252 and crash on emoji in log lines.
    # Force UTF-8 so notifications/traces are encoding-safe everywhere.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
        log.setLevel(logging.INFO)
        log.addHandler(handler)


def trace(event: str, **fields) -> None:
    record = {"ts": time.time(), "event": event, **fields}
    if _logs_dir is not None:
        path = _logs_dir / (time.strftime("%Y-%m-%d") + ".jsonl")
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except OSError:
            pass
    log.info("%s %s", event,
             " ".join(f"{k}={v}" for k, v in fields.items()
                      if k not in ("output", "content", "snapshot")))
