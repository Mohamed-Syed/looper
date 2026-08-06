"""Offline CEO-agent test — no network, no tokens, no real models.

Proves the thing that actually matters about a chat surface with write access:
the SAFETY GATES hold. A mocked gateway drives scripted tool_calls through the
real agent loop and the real service layer, so blocks/allows are exercised
end to end rather than asserted in the abstract.

Run: python -m tests.test_ceo
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_ceo_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))
# This suite exercises the app, not the sign-in gate — auth is covered by
# test_webapp_auth.py. Disable it here so every /api call succeeds without a
# session.
os.environ["LOOPER_AUTH_DISABLED"] = "1"

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


class ScriptedGateway:
    """Replays a scripted sequence of assistant messages.

    Each entry is either a list of (tool_name, args) -> emitted as tool_calls,
    or a string -> emitted as the final textual reply.
    """

    def __init__(self, script):
        self._script = list(script)
        self.seen_tools: list[str] = []
        self.last_messages: list[dict] = []

    async def chat_raw(self, model, messages, tools=None, tool_choice="auto",
                       max_tokens=4096, temperature=0.2):
        self.last_messages = messages
        if tools:
            self.seen_tools = [t["function"]["name"] for t in tools]
        if not self._script:
            return {"role": "assistant", "content": "done", "tool_calls": []}
        step = self._script.pop(0)
        if isinstance(step, str):
            return {"role": "assistant", "content": step}
        calls = []
        for i, (name, args) in enumerate(step):
            calls.append({"id": f"call-{i}", "type": "function",
                          "function": {"name": name,
                                       "arguments": json.dumps(args)}})
        return {"role": "assistant", "content": "", "tool_calls": calls}

    async def aclose(self):
        pass


def main() -> int:
    import asyncio

    from webapp import ceo

    # ---- tool registry integrity -----------------------------------------
    print("\ntool registry")
    inv = ceo.tool_inventory()
    tiers = {t["tier"] for t in inv}
    check("tools registered", len(inv) >= 15, f"got {len(inv)}")
    check("all three tiers present", tiers == {"read", "write", "destructive"},
          f"got {tiers}")
    specs = ceo.tool_specs()
    check("every tool has an OpenAI schema", len(specs) == len(inv))
    check("destructive tools are labelled in their description",
          all("[DESTRUCTIVE" in s["function"]["description"]
              for s in specs
              if ceo.TOOLS[s["function"]["name"]][1] == "destructive"))
    # every registered callable must accept the schema's required args
    import inspect
    bad = []
    for name, (fn, _tier, schema) in ceo.TOOLS.items():
        params = set(inspect.signature(fn).parameters)
        for req in schema.get("required", []):
            if req not in params:
                bad.append(f"{name}:{req}")
    check("schema required-args match the callables", not bad, f"mismatch {bad}")

    # ---- policy: writes disabled (explicit flag, not the default) ----------
    print("\npolicy — writes disabled (explicit flag)")
    r = ceo.execute_tool("list_projects", {}, allow_writes=False,
                         confirm_destructive=False)
    check("read tool allowed", r["ok"] is True)

    r = ceo.execute_tool("submit_task",
                         {"project": "project1", "description": "x"},
                         allow_writes=False, confirm_destructive=False)
    check("write tool BLOCKED", r["ok"] is False and r.get("blocked") is True)

    r = ceo.execute_tool("delete_project", {"project_id": "project1"},
                         allow_writes=False, confirm_destructive=True)
    check("destructive BLOCKED even when confirmed, if writes are off",
          r["ok"] is False and r.get("blocked") is True)
    check("project1 still exists after blocked delete",
          any(p["id"] == "project1"
              for p in __import__("webapp.services", fromlist=["x"]
                                  ).list_projects()))

    # ---- policy: writes enabled, destructive unconfirmed ------------------
    print("\npolicy — writes enabled, destructive unconfirmed")
    r = ceo.execute_tool("delete_project", {"project_id": "project1"},
                         allow_writes=True, confirm_destructive=False)
    check("destructive BLOCKED without confirmation",
          r["ok"] is False and r.get("blocked") is True)
    from webapp import services as svc
    check("project1 survived the unconfirmed delete",
          any(p["id"] == "project1" for p in svc.list_projects()))

    r = ceo.execute_tool("submit_task",
                         {"project": "project1",
                          "description": "ceo test task"},
                         allow_writes=True, confirm_destructive=False)
    check("write tool ALLOWED when writes enabled", r["ok"] is True)
    made_id = r["result"]["id"] if r["ok"] else None

    # ---- error handling: never raise, always envelope ---------------------
    print("\nerror handling")
    r = ceo.execute_tool("no_such_tool", {}, allow_writes=True,
                         confirm_destructive=True)
    check("unknown tool -> error envelope, no raise", r["ok"] is False)
    r = ceo.execute_tool("get_task", {"task_id": "nope"}, allow_writes=True,
                         confirm_destructive=True)
    check("missing record -> error envelope", r["ok"] is False)
    r = ceo.execute_tool("submit_task", {"bogus_arg": 1}, allow_writes=True,
                         confirm_destructive=True)
    check("bad arguments -> error envelope", r["ok"] is False)
    r = ceo.execute_tool("submit_task",
                         {"project": "ghost", "description": "x"},
                         allow_writes=True, confirm_destructive=True)
    check("unknown project -> error envelope", r["ok"] is False)

    # ---- audit log --------------------------------------------------------
    print("\naudit log")
    audit = ceo.read_audit(200)
    check("audit recorded entries", len(audit) >= 6, f"got {len(audit)}")
    check("blocked calls are audited",
          any(a["outcome"] == "blocked" for a in audit))
    check("successful calls are audited",
          any(a["outcome"] == "ok" for a in audit))
    check("audit rows carry tool+tier+ts",
          all({"tool", "tier", "ts", "outcome"} <= set(a) for a in audit))

    # ---- agent loop: multi-round tool use ---------------------------------
    print("\nagent loop (scripted gateway, no network)")
    ceo.clear_history()
    gw = ScriptedGateway([
        [("list_projects", {})],
        [("submit_task", {"project": "project1",
                          "description": "build a landing page"})],
        "Submitted to project1; its leader will do the work.",
    ])
    ceo.OpenAICompatibleGateway = lambda cfg: gw

    out = asyncio.run(ceo.chat("build me a landing page", allow_writes=True))
    check("agent produced a reply", "Submitted" in out["reply"], out["reply"][:80])
    check("agent executed 2 tools", len(out["actions"]) == 2,
          str([a["tool"] for a in out["actions"]]))
    check("all actions succeeded", all(a["ok"] for a in out["actions"]))
    check("multi-round loop ran", out["rounds"] == 3, str(out["rounds"]))
    check("tool schemas were offered to the model", "submit_task" in gw.seen_tools)
    # the tool results must be fed back as role=tool with matching call ids
    roles = [m["role"] for m in gw.last_messages]
    check("tool results fed back into the conversation", "tool" in roles)
    check("system prompt states the no-deliverable-code rule",
          "NEVER write deliverable code" in gw.last_messages[0]["content"])

    hist = ceo.load_history()
    check("history persisted with the action trail",
          len(hist) == 2 and hist[1].get("actions"))

    # ---- agent loop honours the block, and reports it ---------------------
    print("\nagent loop — advisory mode blocks the mutation")
    ceo.clear_history()
    before = len(svc.list_tasks(limit=500))
    gw2 = ScriptedGateway([
        [("submit_task", {"project": "project1", "description": "nope"})],
        "I can't submit that — write access is disabled.",
    ])
    ceo.OpenAICompatibleGateway = lambda cfg: gw2
    out2 = asyncio.run(ceo.chat("submit something", allow_writes=False))
    check("mutation reported blocked", out2["actions"][0]["blocked"] is True)
    after = len(svc.list_tasks(limit=500))
    check("NO task was actually created in advisory mode", before == after,
          f"{before} -> {after}")

    # ---- runaway protection ----------------------------------------------
    print("\nrunaway protection")
    ceo.clear_history()
    gw3 = ScriptedGateway([[("list_projects", {})]] * 50)
    ceo.OpenAICompatibleGateway = lambda cfg: gw3
    out3 = asyncio.run(ceo.chat("loop forever", allow_writes=True))
    check("round cap enforced", out3["rounds"] <= ceo.MAX_ROUNDS,
          str(out3["rounds"]))
    check("tool-call ceiling enforced",
          len(out3["actions"]) <= ceo.MAX_TOOL_CALLS,
          str(len(out3["actions"])))
    check("capped run still returns a reply", bool(out3["reply"]))

    # ---- destructive path, fully confirmed, actually works ----------------
    print("\ndestructive path (confirmed) genuinely executes")
    if made_id:
        r = ceo.execute_tool("delete_task", {"task_id": made_id},
                             allow_writes=True, confirm_destructive=True)
        check("confirmed destructive executes", r["ok"] is True)
        check("task really gone", svc.get_task(made_id) is None)

    # ---- status posture ---------------------------------------------------
    print("\nstatus")
    st = ceo.status()
    check("status reports the env flag",
          st["env_flag"] == "LOOP_CEO_ALLOW_WRITES")
    check("status counts tools by tier", set(st["tiers"]) ==
          {"read", "write", "destructive"}, str(st["tiers"]))
    check("writes default ON in this test env", st["allow_writes"] is True)

    # ---- inverted guard: default ON, opt-out via falsey env value ----------
    print("\nwrites_enabled() — inverted guard")
    saved = os.environ.pop("LOOP_CEO_ALLOW_WRITES", None)
    try:
        check("no env var -> writes ON", ceo.writes_enabled() is True)
        for off in ("0", "false", "no", "off", "FALSE", "Off"):
            os.environ["LOOP_CEO_ALLOW_WRITES"] = off
            check(f"LOOP_CEO_ALLOW_WRITES={off} -> writes OFF",
                  ceo.writes_enabled() is False)
        os.environ["LOOP_CEO_ALLOW_WRITES"] = "1"
        check("LOOP_CEO_ALLOW_WRITES=1 -> writes ON",
              ceo.writes_enabled() is True)
    finally:
        if saved is None:
            os.environ.pop("LOOP_CEO_ALLOW_WRITES", None)
        else:
            os.environ["LOOP_CEO_ALLOW_WRITES"] = saved

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("CEO AGENT TEST OK — tool registry, three-tier policy gates, audit "
          "log, multi-round agent loop, runaway caps, and advisory-mode "
          "no-op all verified offline.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
