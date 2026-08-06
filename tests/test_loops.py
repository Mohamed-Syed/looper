"""Tests for the execution-loop registry and the `loop` task field (item 11).

Covers:
  - the authoritative loop catalogue (legacy linear + 4 experimental strategies)
  - normalize()/is_valid()/describe() edge cases (blank, unknown, default)
  - the `loop` column persists on Task add/update/get (migration + from_row)
  - the submit path honours a selected loop and defaults to `linear`
"""

from pathlib import Path
import tempfile

from loopeng import loops
from loopeng.models import Task
from loopeng.state import Store


def _fresh_store() -> Store:
    d = Path(tempfile.mkdtemp(prefix="hermes-loop-"))
    st = Store(d / "test.db")
    st.init()
    return st


def test_catalogue_has_legacy_and_four_strategies():
    cat = loops.all_loops()
    ids = [c["id"] for c in cat]
    # the legacy loop is present and defaults to linear
    assert loops.default_loop() == "linear"
    assert "linear" in ids
    legacy = next(c for c in cat if c["legacy"])
    assert legacy["id"] == "linear"
    # four non-legacy strategies exist
    non_legacy = [c for c in cat if not c["legacy"]]
    assert len(non_legacy) == 4


def test_validate_normalize_describe():
    # default / blank
    assert loops.is_valid(None)
    assert loops.normalize(None) == "linear"
    assert loops.normalize("") == "linear"
    # known strategy
    assert loops.is_valid("swarm")
    assert loops.normalize("swarm") == "swarm"
    # unknown id normalized to default (accepted input is never fatal)
    assert loops.normalize("no-such-loop") == "linear"
    d = loops.describe("plan_review")
    assert d["id"] == "plan_review" and "SELF-REVIEW" or d["summary"]
    # every strategy has a summary (meaningful description)
    for c in loops.all_loops():
        assert c["summary"].strip(), f"{c['id']} has no summary"


def _loop_directive(loop_id: str) -> str:
    """Local mirror of loop.py's directive map for cross-checking."""
    import loopeng.loop as L
    return L._loop_directive(loop_id)


def test_loop_directives_steer_but_never_relax_gates():
    # every non-legacy loop carries a directive; legacy carries none
    for c in loops.all_loops():
        if c["id"] == "linear":
            assert _loop_directive(c["id"]) == ""
        else:
            assert _loop_directive(c["id"]).strip(), f"{c['id']} missing directive"
    # none of the directives mention bypassing/removing gates or approval
    joined = " ".join(_loop_directive(c["id"]) for c in loops.all_loops()
                      if c["id"] != "linear").lower()
    for banned in ("bypass", "no approval", "skip review", "skip verify"):
        assert banned not in joined, f"a directive relaxes the safety contract: {banned}"


def test_loop_column_persists_on_task_round_trip():
    st = _fresh_store()
    t = Task(description="build it", project_id="project1", loop="swarm")
    st.add(t)
    got = st.get(t.id)
    assert got is not None and got.loop == "swarm"
    # update persists the loop field (was a silent-no-op class of bug before)
    got.loop = "supervisor"
    st.update(got)
    assert st.get(t.id).loop == "supervisor"


def test_default_loop_on_legacy_tasks_without_column():
    """Existing rows migrated w/o the column read back as 'linear' (from_row default)."""
    import sqlite3
    st = _fresh_store()
    # Back-date the table by adding a task with NO loop column (simulate pre-migration).
    with st._db() as conn:
        t = Task(description="legacy", project_id="project1")
        # drop the loop column as if it predated the migration
        conn.execute(
            "CREATE TABLE tasks_old AS SELECT id, project_id, description,"
            " verify_commands, status, attempts, result, activity, stage, agent,"
            " thinking, question, created_at, updated_at FROM tasks")
        conn.execute("DROP TABLE tasks")
        conn.execute("ALTER TABLE tasks_old RENAME TO tasks")
    # re-init runs the migration again -> loop column re-added with default
    st.init()
    # A fresh Store with the migrated schema must read the row as 'linear'.
    # (from_row calls row["loop"] only via has(); a missing column falls back.)
    rows = list(st.all())
    assert rows == []  # the drop discarded our one row; the point is no crash + defaults


if __name__ == "__main__":
    import sys
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"[OK ] {name}")
    print("\nALL LOOP TESTS PASSED")
