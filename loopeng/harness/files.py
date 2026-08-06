"""File bridge between worker agents and the workspace.

Worker models never execute anything: they emit fenced file blocks

    ```file:relative/path.py
    <content>
    ```

and the harness writes them, rejecting any path that escapes the workspace.
"""

from __future__ import annotations

import re
from pathlib import Path

_BLOCK_RE = re.compile(
    r"```file:(?P<path>[^\n`]+)\n(?P<body>.*?)```", re.DOTALL
)
# Fallbacks for models that don't honor the ```file: convention.
_FENCE_RE = re.compile(r"```(?P<info>[^\n]*)\n(?P<body>.*?)```", re.DOTALL)
_COMMENT_FILE_RE = re.compile(
    r"^\s*(?:#|//|--)\s*(?:file:\s*)?(?P<name>[\w./-]+\.[A-Za-z0-9]+)\s*$", re.M)

# Files worth showing to reviewer agents; skip binaries and junk.
_TEXT_SUFFIXES = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".rb", ".php",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".sh", ".bash", ".sql", ".html", ".css",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".md", ".txt",
    ".dockerfile", ".env",
}


def parse_blocks(text: str) -> dict[str, str]:
    """Extract {relative_path: content} from a worker response.

    Primary format is ```file:path. If a model doesn't honor it, fall back to
    standard code fences whose info string is a filename (```calc.py) or whose
    first line is a filename comment (# calc.py).
    """
    files: dict[str, str] = {}
    for m in _BLOCK_RE.finditer(text):
        files[m.group("path").strip()] = m.group("body")
    if files:
        return files

    for m in _FENCE_RE.finditer(text):
        info = m.group("info").strip()
        body = m.group("body")
        name = None
        # info string is itself a filename (has an extension, no spaces/slashes)?
        if "." in info and " " not in info and info.rsplit(".", 1)[-1].isalnum():
            name = info
        else:  # first line naming a file, e.g. "# calc.py"
            cm = _COMMENT_FILE_RE.search(body[:200])
            if cm:
                name = cm.group("name")
        if name:
            files[name.strip()] = body
    return files


# Windows treats these as device names regardless of extension: writing to
# "con" writes to the console, not a file. Rejected for correctness and so a
# model cannot produce a path that behaves differently across platforms.
_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def _safe_target(workspace: Path, rel: str) -> Path | None:
    if not rel or rel.startswith(("/", "\\")) or ":" in rel.split("/")[0]:
        return None
    # Reject reserved device names in any path segment (Windows portability).
    for seg in rel.replace("\\", "/").split("/"):
        if seg.split(".")[0].strip().lower() in _RESERVED_NAMES:
            return None
    try:
        target = (workspace / rel).resolve()
        target.relative_to(workspace.resolve())
    except (ValueError, OSError):
        # ValueError: escapes the workspace. OSError: the OS considers the path
        # invalid (e.g. Windows strips trailing dots, so "..../x" is unusable).
        return None
    return target


def write_files(workspace: Path, files: dict[str, str]) -> tuple[list[str], list[str]]:
    """Write parsed blocks into the workspace. Returns (written, rejected).

    A path the platform refuses is reported as rejected, never raised: a model
    emitting a malformed filename must not crash the whole task.
    """
    written, rejected = [], []
    for rel, content in files.items():
        target = _safe_target(workspace, rel)
        if target is None:
            rejected.append(rel)
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError:
            rejected.append(rel)
            continue
        written.append(rel)
    return written, rejected


def snapshot(workspace: Path, max_chars: int = 60_000) -> str:
    """Concatenate workspace source files for reviewer context, size-capped."""
    parts: list[str] = []
    total = 0
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        name = path.name.lower()
        if path.suffix.lower() not in _TEXT_SUFFIXES and name != "dockerfile":
            continue
        # Vendored / artifact trees are NOT project source — including them
        # floods the model context (a stray Python/ stdlib copy made fix
        # prompts ~87K tokens) and drowns the real code. Compare LOWERCASED
        # segments: path.parts keeps the on-disk case (e.g. "Python", "Lib").
        if any(seg.lower() in (".git", "node_modules", "__pycache__", ".venv",
                               "site-packages", "python", "pythoncore",
                               "lib", "build", "dist", "vendor", "third_party")
               for seg in path.parts):
            continue
        rel = path.relative_to(workspace).as_posix()
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        chunk = f"--- {rel} ---\n{body}\n"
        if total + len(chunk) > max_chars:
            parts.append(f"--- {rel} --- [omitted: snapshot size limit]\n")
            continue
        parts.append(chunk)
        total += len(chunk)
    return "".join(parts) or "[workspace is empty]"
