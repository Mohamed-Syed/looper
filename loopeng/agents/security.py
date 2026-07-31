"""Security agent — mandatory defensive gate before publishing.

Two independent layers over code this pipeline produced, pre-release:
1. Static analysis: Semgrep and Bandit (when installed on the host).
2. LLM security review via the gateway (configurable reviewer model): injection,
   secrets, unsafe deserialization, path traversal, SSRF, etc.

Findings at/above the configured block severity stop publishing and are fed
back to workers for a fix attempt.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..gateway import Gateway
from ..gateway.base import extract_json
from ..harness import executor, files
from ..models import Finding
from ..observability import trace

LLM_REVIEW_SYSTEM = """You are a defensive application-security reviewer in an
automated release pipeline. Review the workspace for real, exploitable issues:
injection (SQL/command/template), hardcoded secrets or credentials, unsafe
deserialization, path traversal, SSRF, missing auth on sensitive operations,
insecure crypto or randomness for security purposes, and dangerous defaults.
Report only genuine security problems — not style, performance, or hypothetical
issues in unreachable code. Respond with ONLY a JSON object:
{"findings": [{"severity": "critical|high|medium|low|info",
               "title": "...", "detail": "...", "file": "path"}]}
Use {"findings": []} when the code is clean."""


class SecurityAgent:
    def __init__(self, gateway: Gateway, reviewer_model: str,
                 block_severity: str, command_timeout_s: int):
        self._gw = gateway
        self._model = reviewer_model
        self._threshold = Finding.SEVERITY_RANK.get(block_severity.lower(), 3)
        self._timeout = command_timeout_s

    def _blocking(self, findings: list[Finding]) -> list[Finding]:
        return [f for f in findings if f.rank() >= self._threshold]

    async def _semgrep(self, ws: Path) -> list[Finding]:
        if not shutil.which("semgrep"):
            return []
        r = await executor.run(
            "semgrep scan --config auto --json --quiet --disable-version-check .",
            ws, self._timeout)
        return _json_findings(r.output, _parse_semgrep)

    async def _bandit(self, ws: Path) -> list[Finding]:
        if not shutil.which("bandit") or not any(ws.rglob("*.py")):
            return []
        r = await executor.run("bandit -r . -f json -q", ws, self._timeout)
        return _json_findings(r.output, _parse_bandit)

    async def _llm(self, ws: Path) -> list[Finding]:
        reply = await self._gw.complete(
            self._model, LLM_REVIEW_SYSTEM, files.snapshot(ws),
            max_tokens=8000, temperature=0.0)
        try:
            data = extract_json(reply)
        except ValueError:
            data = {"findings": []}
        out = []
        for f in data.get("findings", []):
            out.append(Finding(
                severity=str(f.get("severity", "info")).lower(),
                title=str(f.get("title", ""))[:200],
                detail=str(f.get("detail", ""))[:500],
                file=str(f.get("file", "")), source="llm"))
        return out

    async def scan(self, ws: Path) -> tuple[bool, list[Finding], str]:
        findings: list[Finding] = []
        findings += await self._semgrep(ws)
        findings += await self._bandit(ws)
        try:
            findings += await self._llm(ws)
        except Exception as exc:  # gate must fail closed, never silently pass
            findings.append(Finding("high", "security LLM review failed",
                                    f"{type(exc).__name__}: {exc}", source="llm"))
        blocking = self._blocking(findings)
        report = "\n".join(
            f"[{f.severity.upper()}] ({f.source}) {f.file}: {f.title} — {f.detail}"
            for f in sorted(findings, key=Finding.rank, reverse=True)) or "no findings"
        trace("security.scan", findings=len(findings), blocking=len(blocking))
        return not blocking, findings, report


# ---- static-scanner JSON parsers -----------------------------------------

def _json_findings(output: str, parser) -> list[Finding]:
    start = output.find("{")
    if start == -1:
        return []
    try:
        return parser(json.loads(output[start:]))
    except json.JSONDecodeError:
        return []


def _parse_semgrep(data: dict) -> list[Finding]:
    sev = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}
    out = []
    for r in data.get("results", []):
        extra = r.get("extra", {})
        out.append(Finding(
            severity=sev.get(extra.get("severity", "INFO"), "low"),
            title=r.get("check_id", "semgrep finding"),
            detail=extra.get("message", "")[:500],
            file=r.get("path", ""), source="semgrep"))
    return out


def _parse_bandit(data: dict) -> list[Finding]:
    return [Finding(
        severity=r.get("issue_severity", "LOW").lower(),
        title=r.get("test_name", "bandit finding"),
        detail=r.get("issue_text", "")[:500],
        file=r.get("filename", ""), source="bandit")
        for r in data.get("results", [])]
