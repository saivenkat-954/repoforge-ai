"""JSON and Markdown report exporters for behavioral verification."""

from __future__ import annotations

import json
from pathlib import Path

from repoforge.verification.models import VerificationReport


def export_verification_json(
    report: VerificationReport,
    output_path: str | Path,
) -> Path:
    target = Path(output_path)
    if target.suffix.lower() != ".json":
        target.mkdir(parents=True, exist_ok=True)
        target = target / "verification_report.json"
    else:
        target.parent.mkdir(parents=True, exist_ok=True)

    target.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return target


def export_verification_markdown(
    report: VerificationReport,
    output_path: str | Path,
) -> Path:
    target = Path(output_path)
    if target.suffix.lower() != ".md":
        target.mkdir(parents=True, exist_ok=True)
        target = target / "verification_report.md"
    else:
        target.parent.mkdir(parents=True, exist_ok=True)

    schema_str = report.schema_valid if report.schema_valid is not None else "N/A (no task file)"
    ev_str = report.evidence_valid if report.evidence_valid is not None else "N/A (no task file)"
    exit_str = report.exit_code if report.exit_code is not None else "N/A"
    dur_str = report.duration_seconds if report.duration_seconds is not None else "N/A"

    lines = [
        "# RepoForge AI — Independent Verification Report",
        "",
        f"- **Verification ID:** `{report.verification_id}`",
        f"- **Repository:** `{report.repository_identifier}`",
        f"- **Timestamp (UTC):** {report.timestamp_utc}",
        f"- **Overall Status:** `{report.verification_status.value}`",
        f"- **Requires Human Review:** {report.requires_human_review}",
        "",
        "## Verification Stages",
        "",
        f"- **Schema Valid:** {schema_str}",
        f"- **Evidence Valid:** {ev_str}",
        f"- **Test Discovery:** `{report.test_discovery_status.value}`",
        f"- **Sandbox Availability:** `{report.sandbox_status.value}`",
        f"- **Execution Status:** `{report.execution_status.value}`",
        f"- **Behavioral Assessment:** `{report.behavioral_verification_status.value}`",
        f"- **Exit Code:** {exit_str}",
        f"- **Duration (s):** {dur_str}",
        "",
        "## Discovered Frameworks & Approved Commands",
        "",
        f"- **Frameworks:** {', '.join(report.discovered_test_frameworks) or 'None'}",
    ]

    if report.approved_commands:
        for cmd in report.approved_commands:
            full = " ".join([cmd.executable, *cmd.args])
            lines.append(
                f"- Approved command (`{cmd.framework}`): `{full}` (image: `{cmd.docker_image}`)"
            )
    else:
        lines.append("- Approved commands: None")

    if report.task_results:
        lines.extend(["", "## Task Static & Evidence Verification", ""])
        for tr in report.task_results:
            lines.append(
                f"- **{tr.task_id}** ({tr.title or 'Untitled'}): "
                f"schema={tr.schema_valid}, evidence={tr.evidence_valid}, "
                f"symbols={tr.symbol_resolution_status.value}"
            )
            for err in tr.errors:
                lines.append(f"  - Error: {err}")

    if report.failure_details:
        lines.extend(["", "## Failures & Blocked Details", ""])
        for detail in report.failure_details:
            lines.append(f"- {detail}")

    if report.warnings:
        lines.extend(["", "## Warnings", ""])
        for warning in report.warnings:
            lines.append(f"- {warning}")

    if report.limitations:
        lines.extend(["", "## Limitations", ""])
        for limitation in report.limitations:
            lines.append(f"- {limitation}")

    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def export_verification_reports(
    report: VerificationReport,
    output_path: str | Path,
) -> dict[str, str]:
    target = Path(output_path)
    if target.suffix.lower() == ".json":
        json_file = export_verification_json(report, target)
        md_file = export_verification_markdown(report, target.with_suffix(".md"))
    else:
        json_file = export_verification_json(report, target)
        md_file = export_verification_markdown(report, target)

    return {
        "json": str(json_file.resolve()),
        "markdown": str(md_file.resolve()),
    }
