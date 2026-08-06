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

    # ---- 4. patch-based edits: ```edit: blocks (roadmap item) -------------
    from loopeng.harness import files as files_mod

    with tempfile.TemporaryDirectory(prefix="edit_") as td:
        ws = Path(td)
        (ws / "app.py").write_text("def greet():\n    return \"hi\"\n", encoding="utf-8")

        def read_norm(p):
            with Path(p).open("r", encoding="utf-8", newline="") as fh:
                return fh.read().replace("\r\n", "\n")

        reply = ("```edit:app.py\n### REPLACE\n    return \"hi\"\n"
                 "### WITH\n    return \"hello\"\n```")
        applied, failed = files_mod.apply_edits(ws, reply)
        check("edit block applies a surgical replace", applied == ["app.py"], applied)
        check("edit block failure list is empty", failed == [], failed)
        check("edited content landed", read_norm(ws / "app.py") ==
              "def greet():\n    return \"hello\"\n")

        # a second edit on the SAME file in one reply (multi-edit)
        reply2 = ("```edit:app.py\n### REPLACE\ndef greet():\n"
                  "### WITH\n    def greet(name):\n```\n"
                  "```edit:app.py\n### REPLACE\n    return \"hello\"\n"
                  "### WITH\n    return f\"hello {name}\"\n```")
        applied2, failed2 = files_mod.apply_edits(ws, reply2)
        check("multiple edits in one reply all apply", len(applied2) == 2, applied2)
        check("both edits landed",
              read_norm(ws / "app.py") == '    def greet(name):\n    return f"hello {name}"\n')

        # non-matching snippet -> surfaced failure, file untouched
        bad = "```edit:app.py\n### REPLACE\n    return \"nope\"\n### WITH\n    x\n```"
        _, failed_bad = files_mod.apply_edits(ws, bad)
        check("non-matching REPLACE is reported, never silent",
              len(failed_bad) == 1 and "not found" in failed_bad[0][1], failed_bad)
        check("file unchanged after a failed edit",
              'return f"hello {name}"' in (ws / "app.py").read_text())

        # edit on a non-existent file -> clear failure
        _, failed_missing = files_mod.apply_edits(
            ws, "```edit:nope.py\n### REPLACE\na\n### WITH\nb\n```")
        check("edit on a missing file reports 'does not exist'",
              len(failed_missing) == 1 and "does not exist" in failed_missing[0][1],
              failed_missing)

        # unsafe path (traversal) is rejected
        _, failed_unsafe = files_mod.apply_edits(
            ws, "```edit:../evil.py\n### REPLACE\na\n### WITH\nb\n```")
        check("unsafe edit path rejected", len(failed_unsafe) == 1, failed_unsafe)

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
