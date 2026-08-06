"""Assistant chatbox service — your GPT-OSS-120b platform manager.

A single chat surface where you talk to the assistant leader (default
GPT-OSS-120b via OpenRouter), upload documents of any type, and let it manage
the whole platform: ask about projects/tasks, have it create tasks, inspect
memory, etc.

Design:
- Model access goes ONLY through the LiteLLM gateway (no vendor SDK).
- The default model is `assistant-leader` (gpt-oss-120b via OpenRouter), but
  any registered alias is selectable.
- Document upload extracts text (txt/md/pdf/docx) and stores it into the
  memory backbone so the assistant can retrieve it in-chat.
- Voice: the web UI captures audio and posts a transcript (or we call an STT
  endpoint); this module accepts an already-transcribed `message`, so voice is
  a thin client-side wrapper around the same chat endpoint.
- No cloud key? We return a clean error instead of crashing.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import UploadFile

from loopeng.config import load
from loopeng.gateway.openai_compatible import OpenAICompatibleGateway, GatewayError
from loopeng.providers import ASSISTANT_LEADER_ALIAS, get_provider
from fastapi import UploadFile

# Where chat history + uploaded-doc text live. Derived from the active config
# home (LOOP_HOME) at call time — NOT a fixed path — so separate homes (and
# separate test runs) never collide on the same chat files. This is what keeps
# a fresh LOOP_HOME from inheriting another run's task-chat threads.
def _chat_home() -> Path:
    try:
        from loopeng.config import load
        return load().paths.home / "assistant"
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "assistant"


def _ensure() -> None:
    _chat_home().mkdir(parents=True, exist_ok=True)


def _load_history() -> list[dict]:
    f = _chat_home() / "chat_history.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []
    return []


def _save_history(hist: list[dict]) -> None:
    _ensure()
    # keep last 500 turns
    hist = hist[-500:]
    f = _chat_home() / "chat_history.json"
    f.write_text(json.dumps(hist, indent=2, ensure_ascii=False),
                 encoding="utf-8")


def list_history() -> list[dict]:
    return _load_history()


def clear_history() -> None:
    _save_history([])


def _system_prompt() -> str:
    return (
        "You are the Looper platform assistant — a platform manager for an "
        "autonomous loop-engineering system. You help the user understand and "
        "operate the platform: projects, tasks, models/providers, memory, and "
        "the agent graph. Be concise and concrete. When the user wants to "
        "launch work, propose a task description they can submit. You do not "
        "execute code yourself; you advise and manage."
    )


async def chat(message: str, *, model: str = ASSISTANT_LEADER_ALIAS,
               history: list[dict] | None = None,
               use_memory: bool = True) -> str:
    """One-shot assistant reply. Raises RuntimeError if the gateway/model fails."""
    cfg = load()
    gw = OpenAICompatibleGateway(cfg.gateway)
    try:
        # Build the message list: system + (optional memory) + prior history + now
        sys = _system_prompt()
        if use_memory:
            try:
                from loopeng.membackbone import MemoryBackbone
                mb = MemoryBackbone(cfg.paths.home)
                mem = mb.search(message, limit=5)
                if mem:
                    sys += "\n\nRelevant memory:\n" + "\n".join(
                        f"- {m['memory']}" for m in mem[:5])
            except Exception:  # noqa: BLE001
                pass

        msgs = [{"role": "system", "content": sys}]
        for turn in (history or _load_history()[-12:]):
            role = turn.get("role")
            content = turn.get("content", "")
            if role in ("user", "assistant") and content:
                msgs.append({"role": role, "content": content})
        msgs.append({"role": "user", "content": message})

        reply = await gw.complete(model, sys, message)
        # Persist the exchange.
        hist = _load_history()
        hist.append({"role": "user", "content": message,
                     "ts": time.time()})
        hist.append({"role": "assistant", "content": reply,
                     "ts": time.time(), "model": model})
        _save_history(hist)
        return reply
    except GatewayError as exc:
        raise RuntimeError(f"model '{model}' unreachable: {exc}") from exc
    finally:
        await gw.aclose()


async def stream_chat(message: str, *, model: str = ASSISTANT_LEADER_ALIAS,
                      use_memory: bool = True) -> AsyncIterator[str]:
    """Minimal streaming shim: yields the full reply in one chunk.

    The gateway client is request/response; true token streaming would need an
    SSE path on the gateway. We expose the same async-iterator interface so the
    UI can upgrade later without changing call sites.
    """
    try:
        reply = await chat(message, model=model, use_memory=use_memory)
    except RuntimeError as exc:
        yield f"[error] {exc}"
        return
    yield reply


# ---------------------------------------------------------------------------
# Document ingestion
# ---------------------------------------------------------------------------
def extract_text(filename: str, data: bytes) -> str:
    """Extract plain text from an uploaded file. Supports txt/md/py/json and
    best-effort pdf/docx (requires pdfminer.six / python-docx when present)."""
    lower = filename.lower()
    if lower.endswith((".txt", ".md", ".py", ".json", ".csv", ".yaml", ".yml",
                       ".log", ".html", ".css", ".js", ".ts", ".go", ".rs",
                       ".java", ".c", ".cpp", ".h")):
        try:
            return data.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return ""
    if lower.endswith(".pdf"):
        try:
            from pdfminer.high_level import extract_text as pdf_text  # type: ignore
            import tempfile, os
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(data)
                path = tf.name
            try:
                return pdf_text(path)
            finally:
                os.unlink(path)
        except Exception as exc:  # noqa: BLE001
            return f"[pdf extraction unavailable: {exc}]"
    if lower.endswith(".docx"):
        try:
            from docx import Document  # type: ignore
            import tempfile, os
            with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tf:
                tf.write(data)
                path = tf.name
            try:
                doc = Document(path)
                return "\n".join(p.text for p in doc.paragraphs)
            finally:
                os.unlink(path)
        except Exception as exc:  # noqa: BLE001
            return f"[docx extraction unavailable: {exc}]"
    # Unknown: try utf-8 anyway.
    return data.decode("utf-8", errors="replace")


async def ingest_document(file: UploadFile, *, user_id: str = "platform") -> dict:
    """Save an uploaded file, extract its text, and store it in the memory
    backbone. Returns a summary for the UI."""
    cfg = load()
    data = await file.read()
    text = extract_text(file.filename or "upload.bin", data)
    try:
        from loopeng.membackbone import MemoryBackbone
        mb = MemoryBackbone(cfg.paths.home)
        chunks = mb.add_document(text, source=file.filename or "upload")
        backend = mb.backend
    except Exception as exc:  # noqa: BLE001
        backend, chunks = "error", 0
        text = f"[memory store error: {exc}]"
    # Keep the raw file for reference.
    store_dir = cfg.paths.home / "uploads"
    store_dir.mkdir(parents=True, exist_ok=True)
    dest = store_dir / f"{int(time.time())}_{file.filename}"
    dest.write_bytes(data)
    return {
        "filename": file.filename,
        "bytes": len(data),
        "chars": len(text),
        "chunks_stored": chunks,
        "backend": backend,
        "saved_to": str(dest),
    }


# ---------------------------------------------------------------------------
# Per-task leader chat (used by GET/POST /api/tasks/{id}/chat in the task modal)
# Per-task chats live under the config home so they isolate between runs, just
# like the assistant history above. A task id starting with '#' is sanitised
# to digits so it is a valid, traversal-safe filename.
# ---------------------------------------------------------------------------
def _task_chat_dir() -> Path:
    d = _chat_home() / "task_chats"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _task_chat_file(task_id: str) -> Path:
    # guard against path traversal in task_id: strip everything that isn't
    # alnum / - / _. This is what makes /preview/{id} and /api/tasks/{id}
    # safe even though ids carry a leading '#'.
    safe = "".join(c for c in task_id if c.isalnum() or c in "-_")
    return _task_chat_dir() / f"{safe}.json"


def read_chat(cfg, task_id: str) -> list[dict]:
    """Return the leader chat history for a single task (oldest-first)."""
    f = _task_chat_file(task_id)
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []
    return []


async def ask(cfg, task, question: str) -> str:
    """Ask the leader about a specific task; persists the exchange to a
    per-task history file. Raises RuntimeError if the gateway/model fails.

    The chat lives for the whole lifetime of the task (item 11): it stays
    available after the task is published and is only removed when the task
    itself is deleted. If the task is parked in `needs_input`, the leader is
    told what it asked so the conversation can resolve the blocker.
    """
    model = getattr(task, "leader", None) or ASSISTANT_LEADER_ALIAS
    gw = OpenAICompatibleGateway(cfg.gateway)
    try:
        status = getattr(task, "status", "")
        stage = getattr(task, "stage", "") or status
        activity = getattr(task, "activity", "")
        question_asked = getattr(task, "question", "")
        sys = (
            "You are the Looper LEADER for this task, talking to the user who "
            f"owns it. Task id: {task.id}. Project: "
            f"{getattr(task, 'project_id', '?')}. "
            "Be concise and concrete. Answer from what actually happened on "
            "the task; do not invent results.\n\n"
            "CURRENT SYSTEM STATE (authoritative — explain the real state, "
            "never a generic guess):\n"
            f"- Status: {status}\n"
            f"- Stage: {stage}\n"
            f"- Last activity: {activity or '(none recorded)'}\n"
            f"- Leader's pending question: {question_asked or '(none)'}\n"
            f"Description: {getattr(task, 'description', '')}"
        )
        if status == "needs_input" and question_asked:
            sys += (
                f"\n\nYou are currently BLOCKED waiting on the user. You asked: "
                f"\"{question_asked}\". Their message is likely the answer. "
                "Acknowledge it and state what you will do next. The platform "
                "resumes the task automatically once they answer.")
        result = getattr(task, "result", "")
        if result:
            sys += f"\n\nLatest task result/state:\n{result[:2000]}"

        hist = read_chat(cfg, task.id)[-12:]
        # Full conversation is sent (previously the message list was built and
        # then thrown away, making the leader chat effectively stateless).
        msgs = [{"role": "system", "content": sys}]
        for turn in hist:
            role = turn.get("role")
            content = turn.get("content", "")
            if role in ("user", "assistant") and content:
                msgs.append({"role": role, "content": content})
        msgs.append({"role": "user", "content": question})

        # Persist the user's message BEFORE the gateway call: if the model is
        # unreachable, the bubble must still be in the thread (answer_task has
        # already applied the answer to the task; a thread that silently lost
        # the message would look empty/confusing on reopen). The assistant
        # reply is appended after the call as before.
        hist = read_chat(cfg, task.id)
        hist.append({"role": "user", "content": question, "ts": time.time()})
        _task_chat_file(task.id).write_text(
            json.dumps(hist[-500:], indent=2, ensure_ascii=False), encoding="utf-8")

        # Prefer the full-history call. Fall back to the older single-turn
        # `complete()` for any gateway that predates chat_raw (and for test
        # doubles that only implement complete) — a missing capability should
        # degrade the conversation, not break the chat entirely.
        if hasattr(gw, "chat_raw"):
            raw = await gw.chat_raw(model, msgs, max_tokens=2000)
            reply = (raw.get("content") or "").strip()
        else:
            reply = (await gw.complete(model, sys, question) or "").strip()
        if not reply:
            reply = "(the leader returned an empty reply)"
        hist = read_chat(cfg, task.id)
        hist.append({"role": "assistant", "content": reply,
                     "ts": time.time(), "model": model})
        _task_chat_file(task.id).write_text(
            json.dumps(hist[-500:], indent=2, ensure_ascii=False), encoding="utf-8")
        return reply
    except GatewayError as exc:
        raise RuntimeError(f"model '{model}' unreachable: {exc}") from exc
    finally:
        await gw.aclose()


def delete_chat(task_id: str) -> None:
    """Remove a task's leader chat — called only when the task is deleted."""
    try:
        f = _task_chat_file(task_id)
        if f.exists():
            f.unlink()
    except Exception:  # noqa: BLE001
        pass
