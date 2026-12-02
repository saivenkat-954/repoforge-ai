"""JSON and Markdown report exporters for behavioral verification."""

from __future__ import annotations

import json
from pathlib import Path

from repoforge.agents.codex import _redact
from repoforge.exporter import (
    _escape_inline_code,
    _prepare_output_file,
    _prepare_target_file,
    _safe_write_text,
    _sanitize_markdown_inline,
    _strip_temp_workspace_paths,
)
from repoforge.verification.models import VerificationReport


def _sanitize_diag(value: object) -> str:
    return _strip_temp_workspace_paths(_redact(str(value)))


def export_verification_json(
    report: VerificationReport,
    output_path: str | Path,
) -> Path:
    target = _prepare_target_file(output_path, "verification_report.json", ".json")
    _safe_write_text(
        target,
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return target


def export_verification_markdown(
    report: VerificationReport,
    output_path: str | Path,
) -> Path:
    target = _prepare_target_file(output_path, "verification_report.md", ".md")

    schema_str = report.schema_valid if report.schema_valid is not None else "N/A (no task file)"
    ev_str = report.evidence_valid if report.evidence_valid is not None else "N/A (no task file)"
    exit_str = report.exit_code if report.exit_code is not None else "N/A"
    dur_str = report.duration_seconds if report.duration_seconds is not None else "N/A"

    frameworks = (
        ", ".join(
            _sanitize_markdown_inline(_sanitize_diag(fw))
            for fw in report.discovered_test_frameworks
        )
        or "None"
    )

    lines = [
        "# RepoForge AI — Independent Verification Report",
        "",
        f"- **Verification ID:** `{_escape_inline_code(report.verification_id)}`",
        f"- **Repository:** `{_escape_inline_code(_sanitize_diag(report.repository_identifier))}`",
        f"- **Timestamp (UTC):** {_sanitize_markdown_inline(report.timestamp_utc)}",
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
        f"- **Frameworks:** {frameworks}",
    ]

    if report.approved_commands:
        for cmd in report.approved_commands:
            full = _escape_inline_code(_sanitize_diag(" ".join([cmd.executable, *cmd.args])))
            framework = _escape_inline_code(cmd.framework)
            docker_image = _escape_inline_code(cmd.docker_image)
            lines.append(f"- Approved command (`{framework}`): `{full}` (image: `{docker_image}`)")
    else:
        lines.append("- Approved commands: None")

    if report.task_results:
        lines.extend(["", "## Task Static & Evidence Verification", ""])
        for tr in report.task_results:
            task_id = _sanitize_markdown_inline(_sanitize_diag(tr.task_id))
            title = _sanitize_markdown_inline(_sanitize_diag(tr.title or "Untitled"))
            lines.append(
                f"- **{task_id}** ({title}): "
                f"schema={tr.schema_valid}, evidence={tr.evidence_valid}, "
                f"symbols={tr.symbol_resolution_status.value}"
            )
            for err in tr.errors:
                lines.append(f"  - Error: {_sanitize_markdown_inline(_sanitize_diag(err))}")

    if report.failure_details:
        lines.extend(["", "## Failures & Blocked Details", ""])
        for detail in report.failure_details:
            lines.append(f"- {_sanitize_markdown_inline(_sanitize_diag(detail))}")

    if report.warnings:
        lines.extend(["", "## Warnings", ""])
        for warning in report.warnings:
            lines.append(f"- {_sanitize_markdown_inline(_sanitize_diag(warning))}")

    if report.limitations:
        lines.extend(["", "## Limitations", ""])
        for limitation in report.limitations:
            lines.append(f"- {_sanitize_markdown_inline(_sanitize_diag(limitation))}")

    _safe_write_text(target, "\n".join(lines) + "\n", encoding="utf-8")
    return target


def export_verification_reports(
    report: VerificationReport,
    output_path: str | Path,
) -> dict[str, str]:
    target = Path(output_path)
    if target.suffix.lower() == ".json":
        _prepare_target_file(target, "verification_report.json", ".json")
        _prepare_target_file(target.with_suffix(".md"), "verification_report.md", ".md")
        json_file = export_verification_json(report, target)
        md_file = export_verification_markdown(report, target.with_suffix(".md"))
    else:
        _prepare_output_file(target, "verification_report.json")
        _prepare_output_file(target, "verification_report.md")
        json_file = export_verification_json(report, target)
        md_file = export_verification_markdown(report, target)

    return {
        "json": str(json_file.resolve()),
        "markdown": str(md_file.resolve()),
    }
