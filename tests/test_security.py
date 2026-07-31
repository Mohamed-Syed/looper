"""Security regression tests.

These encode security properties that must never silently regress. Each one
corresponds to a finding or a defence verified during a security audit.

Run: python -m tests.test_security
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile

os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(pathlib.Path(__file__).resolve().parent.parent / "config"))

from loopeng.harness.files import write_files
from loopeng.integrations.github import parse_repo_url
from loopeng.models import RepoConfig
from loopeng.repo import Repository, UntrustedRepositoryHost, _redact

FAILURES: list[str] = []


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
    hostile = {
        "../escape.py": "x", "../../deep.py": "x", "/etc/passwd": "x",
        "C:/Windows/evil.dll": "x", "..\\..\\win.py": "x",
        "a/../../../out.py": "x", "./../sneaky.py": "x",
        "....//....//dbl.py": "x", "sub/../../up.py": "x",
        # Windows device names: writing to "con" targets the console, not a file
        "con": "x", "aux.py": "x", "nul/x.py": "x", "COM1.txt": "x",
        # legitimate
        "legit/ok.py": "SAFE", "also_fine.py": "SAFE",
    }
    written, rejected = write_files(ws, hostile)
    check("only safe paths written", sorted(written) == ["also_fine.py", "legit/ok.py"],
          f"got {sorted(written)}")
    check("all hostile paths rejected", len(rejected) == 13, f"got {len(rejected)}")
    check("nothing escaped the workspace", not list(ws.parent.glob("*.py")))


def test_no_crash_on_bad_path() -> None:
    """A malformed filename must be rejected, never raise (would kill the task)."""
    print("\nmalformed path does not crash")
    ws = pathlib.Path(tempfile.mkdtemp()).resolve()
    try:
        _w, rejected = write_files(ws, {"....//....//x.py": "x"})
        check("returned instead of raising", True)
        check("reported as rejected", rejected == ["....//....//x.py"])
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
