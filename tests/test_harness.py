"""Offline harness test — executor fallback + verify defaults.

Regression for the live-user crash on task 10000001: on Windows,
`asyncio.create_subprocess_shell` raises a bare NotImplementedError when the
running event loop is a SelectorEventLoop (uvicorn --reload). The executor
must fall back to a thread-pooled `subprocess.run`, and the verify default
must resolve to the running interpreter rather than a hardcoded `python3`.

Run: python -m tests.test_harness
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_harness_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(name)
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    from loopeng.harness import executor, verify

    # ---- 1. create_subprocess_shell raising NotImplementedError falls back --
    async def _fallback() -> None:
        async def _boom(*_a, **_k):
            raise NotImplementedError

        orig = asyncio.create_subprocess_shell
        asyncio.create_subprocess_shell = _boom
        try:
            with tempfile.TemporaryDirectory(prefix="exec_fb_") as td:
                ws = Path(td)
                r = await executor.run(
                    "python -c \"import sys; sys.exit(0)\"", ws, timeout=30)
                check("NotImplementedError -> to_thread fallback runs the command",
                      r.ok and "[exit 0]" in r.output, r.output[:200])
                r = await executor.run(
                    "python -c \"import sys; sys.exit(7)\"", ws, timeout=30)
                check("fallback reports a non-zero exit",
                      (not r.ok) and "[exit 7]" in r.output, r.output[:200])
        finally:
            asyncio.create_subprocess_shell = orig

    asyncio.run(_fallback())

    # ---- 2. real SelectorEventLoop on Windows (the uvicorn --reload case) --
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

        async def _selector() -> None:
            with tempfile.TemporaryDirectory(prefix="exec_sel_") as td:
                r = await executor.run("ver", Path(td), timeout=30)
                check("SelectorEventLoop (uvicorn --reload) does not crash",
                      r.ok, r.output[:200])

        asyncio.run(_selector())
        asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())

    # ---- 3. verify default resolves to the running interpreter ------------
    async def _verify() -> None:
        with tempfile.TemporaryDirectory(prefix="vf_") as td:
            ws = Path(td)
            r = await verify.run_verification(ws, [])
            check("no .py files -> no commands -> pass", r.ok)
            (ws / "a.py").write_text("x = 1\n", encoding="utf-8")
            r = await verify.run_verification(ws, [])
            check("verify default uses sys.executable (not 'python3')",
                  sys.executable in r.output, r.output[:200])
            check("verify default passes", r.ok, r.output[:200])

    asyncio.run(_verify())

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("HARNESS TEST OK — executor NotImplementedError fallback, "
          "SelectorEventLoop resilience, and interpreter-resolved verify "
          "default all verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
