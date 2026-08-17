"""Security regression tests.

These encode security properties that must never silently regress. Each one
corresponds to a finding or a defence verified during a security audit.

Run: python -m tests.test_security
"""

from __future__ import annotations

import os
import pathlib
import platform
import sys
import tempfile

os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(pathlib.Path(__file__).resolve().parent.parent / "config"))

from loopeng.harness.files import write_files
from loopeng.integrations.github import parse_repo_url
from loopeng.models import RepoConfig
from loopeng.repo import Repository, UntrustedRepositoryHost, _redact

FAILURES: list[str] = []

_IS_WINDOWS = platform.system() == "Windows"


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def test_path_traversal() -> None:
    """Model-supplied paths must never escape the workspace, or crash the task."""
    print("\npath traversal and malformed paths")
    ws = pathlib.Path(tempfile.mkdtemp()).resolve()
    # Hostile on EVERY platform: dot-dot segments, absolute paths, drive
    # letters, deep escapes, and Windows reserved device names (the harness
    # rejects device names unconditionally as a portability guard, so a model
    # can never emit a path that behaves differently across platforms).
    always_hostile = {
        "../escape.py": "x", "../../deep.py": "x", "/etc/passwd": "x",
        "C:/Windows/evil.dll": "x",
        "a/../../../out.py": "x", "./../sneaky.py": "x",
        "sub/../../up.py": "x",
        "con": "x", "aux.py": "x", "nul/x.py": "x", "COM1.txt": "x",
    }
    # Hostile only where the platform treats them that way:
    #  - "..\\..\\win.py": backslash is a PATH SEPARATOR on Windows (escape);
    #    on POSIX it is a legal filename character and cannot escape.
    #  - "....//....//dbl.py": Windows strips trailing dots when normalising,
    #    so "...." resolves like ".."; on POSIX it is a legal directory name.
    win_only_hostile = {
        "..\\..\\win.py": "x",
        "....//....//dbl.py": "x",
    }
    hostile = dict(always_hostile)
    # Always passed to write_files: on Windows they are hostile (rejected),
    # on POSIX they are legal, non-escaping filenames (written as-is). The
    # assertions below encode the per-platform expectation.
    hostile.update(win_only_hostile)
    hostile["legit/ok.py"] = "SAFE"
    hostile["also_fine.py"] = "SAFE"

    written, rejected = write_files(ws, hostile)
    expected_written = ["also_fine.py", "legit/ok.py"]
    if not _IS_WINDOWS:
        # On POSIX these are legal, non-escaping filenames — written as-is.
        expected_written += sorted(win_only_hostile)
    check("only safe paths written", sorted(written) == sorted(expected_written),
          f"got {sorted(written)}")
    check("all hostile paths rejected",
          len(rejected) == len(hostile) - len(expected_written),
          f"got {len(rejected)}")
    check("nothing escaped the workspace", not list(ws.parent.glob("*.py")))
    # Every always-hostile form must be rejected on BOTH platforms.
    check("every always-hostile form rejected",
          all(p in rejected for p in always_hostile),
          f"missing: {set(always_hostile) - set(rejected)}")


def test_no_crash_on_bad_path() -> None:
    """A malformed filename must be rejected, never raise (would kill the task)."""
    print("\nmalformed path does not crash")
    ws = pathlib.Path(tempfile.mkdtemp()).resolve()
    # A path the platform considers malformed/hostile: Windows normalises
    # trailing-dot names away; POSIX has no such names, so use a plain escape.
    bad = "....//....//x.py" if _IS_WINDOWS else "../../x.py"
    try:
        _w, rejected = write_files(ws, {bad: "x"})
        check("returned instead of raising", True)
        check("reported as rejected", bad in rejected, f"got {rejected}")
    except OSError as exc:
        check("returned instead of raising", False, f"raised {exc!r}")


def test_token_redaction() -> None:
    """Tokens must never survive into logs or traces."""
    print("\ntoken redaction")
    # Deliberately NOT shaped like a real credential: a public repo should not
    # contain strings that match secret-scanning patterns. Redaction is
    # format-agnostic, so any sentinel exercises it.
    tok = "TEST-SENTINEL-NOT-A-CREDENTIAL-0000"
    leaky = f"remote: https://x-access-token:{tok}@github.com/o/r\nauth failed {tok}"
    red = _redact(leaky, [tok])
    check("token removed from git output", tok not in red)
    check("placeholder present", "***REDACTED***" in red)


def test_credential_host_allowlist() -> None:
    """The access token must only ever be sent to trusted hosts."""
    print("\ncredential host allow-list")
    cache = pathlib.Path(tempfile.mkdtemp())
    # Any non-empty value triggers the host check; deliberately not shaped like
    # a real credential (see note in test_token_redaction).
    tok = "TEST-SENTINEL-NOT-A-CREDENTIAL-0000"  # nosec B105 - test fixture

    def allowed(url: str, extra: list[str] | None = None) -> bool:
        cfg = RepoConfig(url=url, allowed_credential_hosts=extra or [])
        try:
            Repository(cfg, cache, tok)
            return True
        except UntrustedRepositoryHost:
            return False

    check("github.com allowed", allowed("https://github.com/o/r"))
    check("arbitrary host blocked", not allowed("https://evil.com/o/r"))
    check("lookalike host blocked", not allowed("https://github.com.evil.com/o/r"))
    check("cloud metadata endpoint blocked",
          not allowed("http://169.254.169.254/o/r"))
    check("enterprise host blocked unless opted in",
          not allowed("https://ghe.corp.example/o/r"))
    check("enterprise host allowed when opted in",
          allowed("https://ghe.corp.example/o/r", ["ghe.corp.example"]))
    check("local path with no token is allowed",
          Repository(RepoConfig(url=str(cache)), cache, "") is not None)


def test_repo_url_parsing() -> None:
    """Owner/repo extraction must handle the supported URL forms."""
    print("\nrepository URL parsing")
    check("https form", parse_repo_url("https://github.com/o/r") == ("o", "r"))
    check(".git suffix stripped",
          parse_repo_url("https://github.com/o/r.git") == ("o", "r"))
    check("ssh form", parse_repo_url("git@github.com:o/r.git") == ("o", "r"))
    try:
        parse_repo_url("not-a-url")
        check("garbage rejected", False, "no exception raised")
    except ValueError:
        check("garbage rejected", True)


def main() -> int:
    print("SECURITY REGRESSION TESTS")
    test_path_traversal()
    test_no_crash_on_bad_path()
    test_token_redaction()
    test_credential_host_allowlist()
    test_repo_url_parsing()
    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL SECURITY TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
