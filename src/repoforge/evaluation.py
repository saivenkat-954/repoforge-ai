"""One-task coding-agent evaluation using isolated workspaces and M9 verification."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from repoforge.agents import (
    AgentAdapter,
    AgentExecutionStatus,
    AgentInput,
    AgentResult,
    CodexAdapter,
    RepositoryWorkspace,
)
from repoforge.task_generation.schemas import CodingTask
from repoforge.verification import (
    SandboxProvider,
    VerificationReport,
    VerificationStatus,
    verify_repository,
)


class EvaluationStatus(StrEnum):
    """Combined outcome without conflating execution and verification."""

    PASSED = "passed"
    FAILED = "failed"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"


class AgentEvaluationReport(BaseModel):
    """Unified agent, verification, and review record for one coding task."""

    evaluation_id: str
    run_id: str
    timestamp_utc: str
    repository_identifier: str
    baseline_commit: str
    task_id: str
    task_title: str
    agent_result: AgentResult
    verification_status: VerificationStatus
    verification_report: VerificationReport | None = None
    verification_detail: str | None = None
    overall_status: EvaluationStatus
    human_review_required: bool = True
    human_review_note: str = (
        "Baseline repository tests do not prove that natural-language acceptance criteria "
        "are satisfied; review the task outcome manually."
    )


async def evaluate_task(
    repository_path: str | Path,
    task: CodingTask,
    *,
    adapter: AgentAdapter | None = None,
    run_id: str | None = None,
    verification_timeout_seconds: int = 60,
    execute_verification: bool = True,
    sandbox_provider: SandboxProvider | None = None,
) -> AgentEvaluationReport:
    """Run an agent in a temporary clone, then independently verify that clone."""
    selected_adapter = adapter or CodexAdapter()
    resolved_run_id = run_id or f"eval-{uuid4().hex}"
    started = time.monotonic()

    with RepositoryWorkspace(repository_path) as workspace:
        agent_input = AgentInput(
            task=task,
            workspace_path=workspace.path,
            run_id=resolved_run_id,
        )
        try:
            agent_result = await selected_adapter.run(agent_input)
        except asyncio.CancelledError:
            agent_result = AgentResult(
                status=AgentExecutionStatus.CANCELLED,
                duration_seconds=time.monotonic() - started,
                error_message="Agent execution was cancelled by the evaluation workflow.",
                error_type="CancelledError",
            )
        except Exception as exc:
            agent_result = AgentResult(
                status=AgentExecutionStatus.FAILED,
                duration_seconds=time.monotonic() - started,
                error_message="The agent adapter raised an exception.",
                error_type=type(exc).__name__ or "AdapterError",
            )

        verification_report: VerificationReport | None = None
        verification_detail: str | None = None
        if agent_result.status is not AgentExecutionStatus.SUCCEEDED:
            verification_status = VerificationStatus.SKIPPED
            verification_detail = "Skipped because agent execution did not succeed."
        else:
            try:
                with tempfile.TemporaryDirectory(prefix="repoforge_task_") as task_dir:
                    task_file = Path(task_dir) / "task.json"
                    task_file.write_text(
                        json.dumps(task.model_dump(mode="json"), ensure_ascii=False),
                        encoding="utf-8",
                    )
                    verification_report = verify_repository(
                        repository_path=workspace.path,
                        task_file=task_file,
                        execute=execute_verification,
                        timeout_seconds=verification_timeout_seconds,
                        sandbox_provider=sandbox_provider,
                    )
                verification_status = verification_report.verification_status
            except Exception as exc:
                verification_status = VerificationStatus.ERROR
                verification_detail = f"Verification raised an exception ({type(exc).__name__})."

        if agent_result.status is not AgentExecutionStatus.SUCCEEDED:
            overall_status = EvaluationStatus.FAILED
        elif verification_status in {VerificationStatus.FAILED, VerificationStatus.ERROR}:
            overall_status = EvaluationStatus.FAILED
        elif (
            verification_status is VerificationStatus.PASSED
            and verification_report is not None
            and not verification_report.requires_human_review
        ):
            overall_status = EvaluationStatus.PASSED
        else:
            overall_status = EvaluationStatus.REQUIRES_HUMAN_REVIEW

        return AgentEvaluationReport(
            evaluation_id=f"evaluation-{uuid4().hex[:12]}",
            run_id=resolved_run_id,
            timestamp_utc=datetime.now(UTC).isoformat(),
            repository_identifier=workspace.repository_path.name,
            baseline_commit=workspace.baseline_commit,
            task_id=task.task_id,
            task_title=task.title,
            agent_result=agent_result,
            verification_status=verification_status,
            verification_report=verification_report,
            verification_detail=verification_detail,
            overall_status=overall_status,
            # M9 checks repository structure and baseline tests, not natural-language
            # acceptance criteria, so each task outcome still needs human review.
            human_review_required=True,
        )


def export_evaluation_reports(
    report: AgentEvaluationReport,
    output_path: str | Path,
) -> dict[str, str]:
    """Write paired JSON and Markdown reports, following M9 path conventions."""
    target = Path(output_path)
    if target.suffix.lower() == ".json":
        json_path = target
        markdown_path = target.with_suffix(".md")
        json_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        target.mkdir(parents=True, exist_ok=True)
        json_path = target / "evaluation_report.json"
        markdown_path = target / "evaluation_report.md"

    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    verification_lines = _verification_markdown(report)
    lines = [
        "# RepoForge Agent Evaluation",
        "",
        f"- **Evaluation ID:** `{report.evaluation_id}`",
        f"- **Run ID:** `{report.run_id}`",
        f"- **Repository:** `{report.repository_identifier}`",
        f"- **Baseline commit:** `{report.baseline_commit}`",
        f"- **Task:** `{report.task_id}` — {report.task_title}",
        f"- **Overall status:** `{report.overall_status.value}`",
        f"- **Agent status:** `{report.agent_result.status.value}`",
        f"- **Verification status:** `{report.verification_status.value}`",
        f"- **Human review required:** {report.human_review_required}",
        "",
        "## Agent execution",
        "",
        f"- Duration (s): {report.agent_result.duration_seconds}",
        f"- Error type: {report.agent_result.error_type or 'None'}",
        f"- Error: {report.agent_result.error_message or 'None'}",
        "",
        "### stdout",
        "",
        *[f"    {line}" for line in report.agent_result.stdout.splitlines()],
        "",
        "### stderr",
        "",
        *[f"    {line}" for line in report.agent_result.stderr.splitlines()],
        "",
        "## Verification",
        "",
        *verification_lines,
        "",
        "## Human review",
        "",
        report.human_review_note,
        "",
        "## Resulting patch",
        "",
        *(
            [f"    {line}" for line in report.agent_result.patch.splitlines()]
            if report.agent_result.patch
            else ["No patch was captured."]
        ),
        "",
    ]
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path.resolve()), "markdown": str(markdown_path.resolve())}


def _verification_markdown(report: AgentEvaluationReport) -> list[str]:
    verification = report.verification_report
    if verification is None:
        return [report.verification_detail or "Verification report was not produced."]

    lines = [
        f"- Test discovery: `{verification.test_discovery_status.value}`",
        f"- Sandbox: `{verification.sandbox_status.value}`",
        f"- Execution: `{verification.execution_status.value}`",
        f"- Behavioral assessment: `{verification.behavioral_verification_status.value}`",
        f"- Schema valid: {verification.schema_valid}",
        f"- Evidence valid: {verification.evidence_valid}",
        f"- Exit code: {verification.exit_code}",
        f"- Duration (s): {verification.duration_seconds}",
    ]
    for label, value in (
        ("stdout", verification.stdout_summary),
        ("stderr", verification.stderr_summary),
    ):
        if value:
            lines.extend(
                [
                    "",
                    f"### Verification {label}",
                    "",
                    *[f"    {line}" for line in value.splitlines()],
                ]
            )
    for heading, details in (
        ("Failures", verification.failure_details),
        ("Warnings", verification.warnings),
        ("Limitations", verification.limitations),
    ):
        if details:
            lines.extend(
                ["", f"### Verification {heading}", "", *[f"- {item}" for item in details]]
            )
    for task_result in verification.task_results:
        lines.extend(
            [
                "",
                f"### Verified task: {task_result.task_id}",
                "",
                f"- Schema valid: {task_result.schema_valid}",
                f"- Evidence valid: {task_result.evidence_valid}",
                f"- Symbol resolution: `{task_result.symbol_resolution_status.value}`",
                f"- Human review required: {task_result.requires_human_review}",
            ]
        )
        for heading, details in (
            ("Errors", task_result.errors),
            ("Warnings", task_result.warnings),
        ):
            if details:
                lines.extend(["", f"#### {heading}", "", *[f"- {item}" for item in details]])
    for result in verification.execution_results:
        lines.extend(
            [
                "",
                f"### Command result: {result.command.framework}",
                "",
                f"- Status: `{result.execution_status.value}`",
                f"- Exit code: {result.exit_code}",
                f"- Timed out: {result.timed_out}",
                f"- Missing dependencies: {result.missing_dependencies}",
            ]
        )
        for label, value in (
            ("stdout", result.stdout_summary),
            ("stderr", result.stderr_summary),
        ):
            if value:
                lines.extend(
                    ["", f"#### {label}", "", *[f"    {line}" for line in value.splitlines()]]
                )
    return lines
