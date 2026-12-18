#!/usr/bin/env python3
# Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away.
"""Run the assurance controls and assemble the emitter's input files.

Why this exists
---------------
`tools/emit_evidence.py` consumes two files: `results.json`, a map of control
name to a result block, and `findings.json`, the normalized finding list. Before
this tool existed, nothing in the managed pipeline produced either one: the
verify template ran four scanners and then handed the emitter paths that no step
had written, so the run died on `FileNotFoundError: results/findings.json`, and
where it did not die, every required control resolved as BLOCKED because
`load_results()` found no `results.json`.

The difference is who assembles the evidence, not which controls run. This tool
executes the same commands, records the same raw output, and emits exactly the
shapes `emit_evidence` documents, so a consumer's gate cannot drift from the
hosted one.

Fail-closed
-----------
A control that cannot run is recorded as BLOCKED with `missing_tool` set, never
skipped and never PASS. A scanner that exits non-zero on findings is a FAIL for
that control, and its findings are still parsed and reported: a failing control
that reports nothing is how a real finding disappears.

Usage:

    python -m tools.assemble_results --control secret_detection=gitleaks \\
        --control sast=opengrep --results results --out results

Every `--control name=command` runs `command` with `bash -euo pipefail -c`,
captures stdout/stderr and the exit code, and parses the raw output for
findings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.assurance import resolve
from tools.findings import fingerprint
from tools.producers import SHIPPED_SCRIPTS, producer_for, remediation_for

#: Control name -> (raw output file, parser key). The emitter keys results by
#: control name, so these must match `tools/assurance.py` CONTROL_IDS.
CONTROL_ARTIFACTS = {
    "secret_detection": "gitleaks.json",
    "sast": "semgrep.sarif",
    "sbom": "sbom.cdx.json",
    "vulnerability_scan": "grype.json",
    "infrastructure_scan": "trivy.json",
    "markdown_lint": "markdown-lint.json",
    "link_check": "link-check.json",
}

#: Severities that block a control, per the vulnerability policy defaults in
#: standards/security-assurance.md.
BLOCKING_SEVERITIES = {"critical", "high"}
#: Medium findings warn rather than block.
WARNING_SEVERITIES = {"medium"}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tool_version(command: str) -> str:
    """The tool's reported version, or the explicit string "unknown".

    The standard requires `tool_version` to be *recorded*; it does not require every
    scanner to implement `--version`. Returning None left the field absent, which is
    indistinguishable from a producer that never considered it — and the validator
    now rejects that. "unknown" is a truthful value; absence is not.
    """
    name = shlex.split(command)[0]
    for args in (["--version"], ["version"]):
        try:
            # /usr/bin/env resolves the producer's own tool on PATH; no shell.
            out = subprocess.run(
                ["/usr/bin/env", name, *args], text=True, capture_output=True, timeout=60
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if out.returncode in (126, 127):  # env: tool not executable / not found
            continue
        text = (out.stdout or out.stderr or "").strip().splitlines()
        if text:
            return text[0].strip()
    return "unknown"


def parse_gitleaks(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    findings = []
    for entry in payload or []:
        findings.append(
            {
                "control_name": "secret_detection",
                "severity": "critical",
                "scanner": "gitleaks",
                "rule_or_vuln_id": entry.get("RuleID", "gitleaks-rule"),
                "component": entry.get("File", "unknown"),
                "message": entry.get("Description", "secret detected"),
            }
        )
    return findings


#: SARIF reports `error`/`warning`/`note`, not the severity vocabulary the rest
#: of the packet uses. Without this mapping a semgrep ERROR would land as an
#: unknown severity and never block.
SARIF_SEVERITY = {
    "error": "high",
    "warning": "medium",
    "note": "low",
    "none": "low",
}


def _sarif_severity(result: dict[str, Any], rules: dict[str, Any]) -> str:
    """Packet severity for one SARIF result.

    Level per SARIF 2.1.0 3.27.10: `result.level`, else the rule's
    `defaultConfiguration.level` (by `ruleId`), else `warning`. Semgrep and
    opengrep never set `result.level`.

    Only an `error` from a rule tagged `HIGH CONFIDENCE` or `MEDIUM CONFIDENCE`
    blocks: the threshold the trusted verifier and this repository's CI use.
    LOW (or untagged) confidence `error` rules are audit rules; they warn.
    """
    rule = rules.get(result.get("ruleId"), {})
    level = result.get("level")
    if level is None:
        level = (rule.get("defaultConfiguration") or {}).get("level", "warning")
    level = str(level).lower()
    tags = (rule.get("properties") or {}).get("tags") or []
    if level == "error" and not {"HIGH CONFIDENCE", "MEDIUM CONFIDENCE"} & set(tags):
        return "medium"
    return SARIF_SEVERITY.get(level, level)


def parse_semgrep(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    findings = []
    for run in payload.get("runs", []):
        driver = (run.get("tool") or {}).get("driver") or {}
        rules = {rule.get("id"): rule for rule in driver.get("rules") or []}
        for result in run.get("results", []):
            # A result the scanner itself suppressed is not a finding. Semgrep
            # records an in-source `nosemgrep` as `suppressions`, and exits 0 —
            # so counting it reported WARN on a control whose scanner had passed.
            # The suppression is a deliberate, reviewable decision; re-reporting
            # it as a warning is how a security control becomes noise.
            if result.get("suppressions"):
                continue
            location = (result.get("locations") or [{}])[0].get("physicalLocation", {})
            findings.append(
                {
                    "control_name": "sast",
                    "severity": _sarif_severity(result, rules),
                    "scanner": "opengrep",
                    "rule_or_vuln_id": result.get("ruleId", "semgrep-rule"),
                    "component": location.get("artifactLocation", {}).get(
                        "uri", "unknown"
                    ),
                    "message": (result.get("message") or {}).get("text", ""),
                }
            )
    return findings


def parse_grype(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    findings = []
    for match in payload.get("matches", []):
        vulnerability = match.get("vulnerability") or {}
        artifact = (match.get("artifact") or {}).get("name", "unknown")
        findings.append(
            {
                "control_name": "vulnerability_scan",
                "severity": str(vulnerability.get("severity", "unknown")).lower(),
                "scanner": "grype",
                "rule_or_vuln_id": vulnerability.get("id", "UNKNOWN"),
                "component": artifact,
                "message": vulnerability.get("description", ""),
            }
        )
    return findings


def parse_trivy_config(path: Path) -> list[dict[str, Any]]:
    """Trivy `config` (IaC misconfiguration) JSON report."""
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    findings = []
    for result in payload.get("Results", []) or []:
        target = result.get("Target", "unknown")
        for misconfiguration in result.get("Misconfigurations", []) or []:
            findings.append(
                {
                    "control_name": "infrastructure_scan",
                    "severity": str(
                        misconfiguration.get("Severity", "unknown")
                    ).lower(),
                    "scanner": "trivy",
                    "rule_or_vuln_id": misconfiguration.get("ID", "trivy-rule"),
                    "component": target,
                    "message": misconfiguration.get("Title")
                    or misconfiguration.get("Message", ""),
                }
            )
    return findings


#: tools/doc_checks.py report format (the shipped markdown_lint and link_check).
DOC_CHECK_FORMAT = "repo-standards/doc-check/v1"
#: Checker severity -> packet severity: an `error` blocks (FAIL), a `warning`
#: warns (WARN), `info` is recorded and counted only.
DOC_CHECK_SEVERITY = {"error": "high", "warning": "medium", "info": "low"}
#: Paired lint producer exit code when only the documentation checks are blocked.
EX_SKIP = 77


def _doc_check_report(path: Path) -> dict[str, Any] | None:
    """The doc-check report at `path`, or None when absent, unreadable or another format.

    A consumer may override the producer with its own linter; that output is not
    this format and yields nothing here (its exit status still decides the control).
    """
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("format") != DOC_CHECK_FORMAT:
        return None
    return payload


def parse_doc_check(path: Path, control: str) -> list[dict[str, Any]]:
    """Findings from a tools/doc_checks.py report: file, line, rule and severity."""
    payload = _doc_check_report(path)
    if payload is None:
        return []
    return _doc_findings(payload, control)


def _doc_findings(payload: dict[str, Any], control: str) -> list[dict[str, Any]]:
    findings = []
    occurrences: Counter[tuple[str, str]] = Counter()
    checker = payload.get("checker")
    for entry in payload.get("findings") or []:
        if not isinstance(entry, dict):
            continue
        file = str(entry.get("file", "unknown"))
        line = entry.get("line")
        rule = str(entry.get("rule", "doc-check"))
        component = f"{file}:{line}" if line is not None else file
        per_occurrence = control == "lint" and checker == "markdown_lint" and rule == "link-empty-target"
        if control == "lint" and checker == "link_check" and rule.startswith("link-"):
            target_id = entry.get("target_sha256")
            if target_id is None:
                # Older v1 diagnostics can truncate different targets to the same text.
                message = str(entry.get("message", ""))
                target_id = hashlib.sha256(message.encode("utf-8", "surrogatepass")).hexdigest()
                per_occurrence = True
            component = f"{component} [target:{target_id}]"
        if per_occurrence:
            identity = (rule, component)
            occurrences[identity] += 1
            if occurrences[identity] > 1:
                component += f" [occurrence:{occurrences[identity]}]"
        findings.append(
            {
                "control_name": control,
                "severity": DOC_CHECK_SEVERITY.get(str(entry.get("severity")), "high"),
                "scanner": "repo-standards-doc-checks",
                "rule_or_vuln_id": rule,
                "component": component,
                "file": file,
                "line": line,
                "message": f"{file}:{line}: {entry.get('message', '')}",
            }
        )
    return findings


def doc_check_verdict(path: Path) -> tuple[str | None, str | None]:
    """(status the checker itself recorded when it is BLOCKED, the checker's notes).

    Only BLOCKED is taken from the report: a tree with nothing to check is not a
    pass, and findings alone cannot say so. Every other status is derived from
    the findings and the exit code, as for any producer.
    """
    payload = _doc_check_report(path)
    if payload is None:
        return None, None
    notes = payload.get("notes") if isinstance(payload.get("notes"), str) else None
    return ("BLOCKED" if payload.get("status") == "BLOCKED" else None), notes


PARSERS = {
    "secret_detection": parse_gitleaks,
    "sast": parse_semgrep,
    "vulnerability_scan": parse_grype,
    "infrastructure_scan": parse_trivy_config,
    "markdown_lint": lambda path: parse_doc_check(path, "markdown_lint"),
    "link_check": lambda path: parse_doc_check(path, "link_check"),
}

#: Controls whose report can record a verdict of its own (see doc_check_verdict).
VERDICTS = {
    "markdown_lint": doc_check_verdict,
    "link_check": doc_check_verdict,
}


def classify_severity(findings: list[dict[str, Any]]) -> str:
    severities = {str(f.get("severity", "")).lower() for f in findings}
    if severities & BLOCKING_SEVERITIES:
        return "FAIL"
    if severities & WARNING_SEVERITIES:
        return "WARN"
    return "PASS"


def _paired_finding_error(entry: Any) -> str | None:
    if not isinstance(entry, dict):
        return "must be an object"
    for field in ("file", "rule", "severity", "message"):
        value = entry.get(field)
        if not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value):
            return f"{field} must be a Unicode string"
    if type(entry.get("line")) is not int or entry["line"] < 1:
        return "line must be a positive integer"
    if entry["severity"] not in DOC_CHECK_SEVERITY:
        return "severity must be error, warning or info"
    if "target_sha256" in entry:
        target_id = entry["target_sha256"]
        if not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-f]{64}", target_id):
            return "target_sha256 must be a lowercase SHA-256 digest"
    return None


def _paired_lint(path: Path, exit_code: int) -> tuple[list[dict[str, Any]], str, str] | None:
    """Opt in by emitting exactly two named, versioned doc-check reports."""
    if not path.is_file():
        return None
    try:
        reports = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        return None
    names = ("markdown_lint", "link_check")
    if not isinstance(reports, dict) or set(reports) != set(names):
        return None
    for name in names:
        report = reports[name]
        if (not isinstance(report, dict) or report.get("format") != DOC_CHECK_FORMAT
                or report.get("checker") != name):
            return None

    unique_findings = {}
    severity_order = ("low", "medium", "high")
    notes = []
    statuses = []
    for name in names:
        report = reports[name]
        status = report.get("status")
        entries = report.get("findings")
        if not isinstance(entries, list):
            statuses.append("FAIL")
            notes.append(f"invalid {name} report")
            continue
        if status not in ("PASS", "WARN", "FAIL", "BLOCKED"):
            statuses.append("FAIL")
            notes.append(f"invalid {name} report")
        else:
            statuses.append(status)
            reason = report.get("notes")
            notes.append(f"{name}={status}" + (f": {reason}" if isinstance(reason, str) and reason else ""))
        valid_entries = []
        for index, entry in enumerate(entries):
            error = _paired_finding_error(entry)
            if error:
                statuses.append("FAIL")
                notes.append(f"invalid {name} report: findings[{index}] {error}")
            else:
                valid_entries.append(entry)
        for finding in _doc_findings({**report, "findings": valid_entries}, "lint"):
            # Repository and control are common to all paired lint findings.
            key = fingerprint("", "", finding["scanner"], finding["rule_or_vuln_id"], finding["component"])
            previous = unique_findings.get(key)
            if previous is None or severity_order.index(finding["severity"]) > severity_order.index(previous["severity"]):
                unique_findings[key] = finding

    findings = list(unique_findings.values())
    severity = classify_severity(findings)
    blocked = "BLOCKED" in statuses
    unexpected_exit = exit_code != 0 and (exit_code != EX_SKIP or not blocked)
    if unexpected_exit:
        notes.append(f"lint command exited {exit_code}")
    if unexpected_exit or "FAIL" in statuses or severity == "FAIL":
        result = "FAIL"
    elif blocked:
        result = "BLOCKED"
    elif "WARN" in statuses or severity == "WARN":
        result = "WARN"
    else:
        result = "PASS"
    return findings, result, "; ".join(notes)


def _archive_lint_artifact(artifact: Path) -> None:
    if not artifact.is_file() and not artifact.is_symlink():
        return
    # Managed verification uploads the entire results directory.
    results_dir = artifact.parent.resolve()
    for path in (tempfile.gettempdir(), "/tmp", "/var/tmp"):
        archive_root = Path(path).resolve()
        if archive_root.is_dir() and not archive_root.is_relative_to(results_dir):
            break
    else:
        raise ValueError(f"cannot archive {artifact} outside the results directory")
    archive = Path(tempfile.mkdtemp(prefix=".lint-archive-", dir=archive_root))
    previous = archive / artifact.name
    shutil.move(artifact, previous)
    print(f"assemble_results: archived previous lint report at {previous}")


def run_control(name: str, command: str, results_dir: Path) -> dict[str, Any]:
    """Execute one control command and return an emitter result block."""
    tool = shlex.split(command)[0]
    started_at = _now()
    start = time.monotonic()

    artifact = results_dir / CONTROL_ARTIFACTS.get(name, f"{name}.out")
    artifact.parent.mkdir(parents=True, exist_ok=True)
    if name == "lint":
        _archive_lint_artifact(artifact)

    missing = shutil_which(tool) is None
    script = SHIPPED_SCRIPTS.get(name)
    if not missing and script in shlex.split(command) and not Path(script).is_file():
        # The shipped producer's managed script is absent: a sync gap, not a finding.
        tool, missing = script, True
    if missing:
        return {
            "status": "BLOCKED",
            "tool": tool,
            "missing_tool": tool,
            "tool_version": None,
            "command": command,
            "started_at": started_at,
            "duration_seconds": 0.0,
            "findings": [],
            "findings_by_severity": {},
            "artifacts": [],
            "evidence_links": [],
        }

    completed = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", command],
        text=True,
        capture_output=True,
        env={**os.environ},
    )
    duration = round(time.monotonic() - start, 3)
    (results_dir / f"{name}.log").write_text(
        (completed.stdout or "") + (completed.stderr or ""), encoding="utf-8"
    )

    findings = PARSERS.get(name, lambda _p: [])(artifact)
    for finding in findings:
        finding.setdefault("control_name", name)

    verdict, notes = VERDICTS.get(name, lambda _p: (None, None))(artifact)
    paired = _paired_lint(artifact, completed.returncode) if name == "lint" else None
    if paired is not None:
        findings, status, notes = paired
    elif verdict == "BLOCKED":
        status = "BLOCKED"
    elif completed.returncode != 0 and not findings:
        # The scanner failed and reported nothing: that is a control failure,
        # not a clean control.
        status = "FAIL"
    else:
        status = classify_severity(findings)

    counts: dict[str, int] = {}
    for finding in findings:
        severity = str(finding.get("severity", "info")).lower()
        counts[severity] = counts.get(severity, 0) + 1

    has_artifact = artifact.is_file() if name == "lint" else artifact.exists()
    return {
        "status": status,
        "tool": tool,
        "tool_version": _tool_version(tool),
        "command": command,
        "started_at": started_at,
        "duration_seconds": duration,
        "findings": findings,
        "findings_by_severity": counts,
        "artifacts": [_artifact_record(artifact)] if has_artifact else [],
        "evidence_links": [str(results_dir / f"{name}.log")],
        **({"notes": notes} if notes else {}),
    }


def _artifact_record(path: Path) -> dict[str, Any]:
    """A schema-valid artifact entry: path plus the digest of its content.

    The packet schema requires an object with `path` and a 64-hex `sha256`, and
    the digest is what substantiates that the report referenced is the report
    that ran. Writing a bare path string failed validation for every packet with
    real scanner output (rs#84).
    """
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"path": path.as_posix(), "sha256": digest, "retention": "ci-artifact"}


def shutil_which(name: str) -> str | None:
    from shutil import which

    return which(name)


def blocked_block(control: str, reason: str) -> dict[str, Any]:
    """A result block for a control that could not be produced.

    The emitter resolves a required control with no result as BLOCKED, so this
    exists to make the *reason* durable: the packet records the control name,
    the remediation, and that nothing was run, instead of a bare absence that
    reads the same as a typo.
    """
    return {
        "status": "BLOCKED",
        "tool": None,
        "tool_version": None,
        "command": None,
        "started_at": _now(),
        "duration_seconds": 0.0,
        "findings": [],
        "findings_by_severity": {},
        "artifacts": [],
        "evidence_links": [],
        "notes": reason,
    }


def load_repo_producers(path: Path | None) -> dict[str, str]:
    """Repository-declared producers from `.repo-standards.yml`.

    A consumer supplies a producer for a control that has no universal command
    (tests, lint, policy_validation, container_scan, ...) here. Without this,
    the only way to satisfy such a control is passing --control by hand, which
    a hosted workflow cannot do, so the declaration has to be durable in the
    repository's own configuration.
    """
    if path is None or not path.exists():
        return {}
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML object")
    declared = ((data.get("assurance") or {}).get("producers")) or {}
    if not isinstance(declared, dict):
        raise ValueError(f"{path}: assurance.producers must be an object")
    for name, command in declared.items():
        if not isinstance(command, str) or not command.strip():
            raise ValueError(
                f"{path}: assurance.producers.{name} must be a non-empty string"
            )
    return declared


def profile_producers(
    profile: str, repo_declared: dict[str, str] | None = None
) -> dict[str, str]:
    """Control name -> producer command for every REQUIRED control of `profile`.

    A required control with no known producer is returned with an empty string
    so the caller records it as BLOCKED with the remediation rather than
    omitting it: omission is indistinguishable from "never required".
    """
    resolved = resolve(profile)
    producers: dict[str, str] = {}
    for name, block in resolved["controls"].items():
        if block["requirement"] != "REQUIRED":
            continue
        producers[name] = producer_for(name, repo_declared=repo_declared) or ""
    return producers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--control",
        action="append",
        default=[],
        metavar="NAME=COMMAND",
        help="Control name and the command that produces its raw output",
    )
    parser.add_argument(
        "--profile",
        help=(
            "Resolve every REQUIRED control of this assurance profile and run "
            "its producer. Controls with no producer are recorded BLOCKED with "
            "the remediation."
        ),
    )
    parser.add_argument(
        "--repo-config",
        type=Path,
        default=None,
        help="Consumer configuration declaring assurance.producers (default: "
        "./.repo-standards.yml when present)",
    )
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    results_dir = args.results
    results_dir.mkdir(parents=True, exist_ok=True)

    repo_config = args.repo_config
    if repo_config is None:
        default_config = Path(".repo-standards.yml")
        repo_config = default_config if default_config.exists() else None
    repo_declared = load_repo_producers(repo_config)

    commands: dict[str, str] = {}
    if args.profile:
        commands.update(profile_producers(args.profile, repo_declared))
    for spec in args.control:
        if "=" not in spec:
            print(
                f"assemble_results: bad --control {spec!r}, expected NAME=COMMAND",
                file=sys.stderr,
            )
            return 2
        name, command = spec.split("=", 1)
        commands[name] = command

    if not commands:
        print(
            "assemble_results: no controls requested; pass --profile or "
            "--control NAME=COMMAND",
            file=sys.stderr,
        )
        return 2

    results: dict[str, Any] = {}
    all_findings: list[dict[str, Any]] = []

    if not commands.get("lint"):
        _archive_lint_artifact(results_dir / _artifact_name("lint"))
    for name in sorted(commands):
        command = commands[name]
        if not command:
            block = blocked_block(
                name,
                f"{name} is REQUIRED by profile {args.profile} but has no "
                f"producer; {remediation_for(name)}",
            )
            results[name] = block
            print(f"assemble_results: {name} status=BLOCKED (no producer)")
            continue
        block = run_control(
            name,
            command.format(artifact=results_dir / _artifact_name(name)),
            results_dir,
        )
        results[name] = block
        all_findings.extend(block["findings"])
        print(
            f"assemble_results: {name} status={block['status']} "
            f"findings={len(block['findings'])}"
        )

    (results_dir / "results.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (results_dir / "findings.json").write_text(
        json.dumps(all_findings, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"assemble_results: wrote {results_dir / 'results.json'} and findings.json")
    return 0


def _artifact_name(name: str) -> str:
    return CONTROL_ARTIFACTS.get(name, f"{name}.out")


if __name__ == "__main__":
    raise SystemExit(main())
