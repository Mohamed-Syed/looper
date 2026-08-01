"""Looper Web — a top-end web console for the Looper platform.

Exposes every CLI capability (projects, task submission, live status, the human
approval gate, per-project memory, model registry, traces) over a REST + live
WebSocket API, plus an in-process daemon controller so the whole autonomous
engine runs from one web application. Provider-agnostic and dependency-light:
the web layer reuses the exact same `loopeng` core the CLI uses — it never
reimplements pipeline logic.
"""

__all__ = ["create_app"]


def create_app():
    # Imported lazily so `import webapp` stays cheap and side-effect free.
    from .server import create_app as _create_app
    return _create_app()
