"""One-task coding-agent evaluation using isolated workspaces and M9 verification."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field

from repoforge.agents import (
    AgentAdapter,
    AgentExecutionStatus,
    AgentInput,
    AgentResult,
    CodexAdapter,
    RepositoryWorkspace,
)
from repoforge.agents.workspace import WorkspaceCleanupError
from repoforge.task_generation.schemas import CodingTask
from repoforge.verification import (
    SandboxProvider,
    SandboxStatus,
    StageStatus,
    TestDiscoveryStatus,
    VerificationReport,
    VerificationStatus,
    verify_repository,
)


class EvaluationStatus(StrEnum):
    """Combined outcome without conflating execution and verification."""

    PASSED = "passed"
    FAILED = "failed"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"


class TaskCorrectnessStatus(StrEnum):
    """Explicit assessment of whether task correctness has been established."""

    NOT_VERIFIED_AGENT_FAILED = "not_verified_agent_failed"
    NOT_VERIFIED_EXECUTION_SKIPPED = "not_verified_execution_skipped"
    NOT_VERIFIED_BASELINE_ONLY = "not_verified_baseline_only"
    NOT_VERIFIED_EXECUTION_FAILED = "not_verified_execution_failed"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"


_DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_DIFF_HEADER_RE = re.compile(r"^(?:---|\+\+\+) (.+?)(?:\t.*)?$")
_TEMP_WORKSPACE_RE = re.compile(
    r"(?:/?[A-Za-z]:)?(?:[/\\]+[^\s`\"'()[\]]+)*[/\\]+repoforge_agent_[A-Za-z0-9_]+[/\\]+workspace[/\\]*"
)
_MARKDOWN_STDOUT_LIMIT = 1200


def _extract_changed_files(patch: str | None) -> list[str]:
    """Extract unique repository-relative changed file paths from a unified diff."""
    if not patch or not patch.strip():
        return []

    files: list[str] = []

    def _add_candidate(raw: str) -> None:
        cleaned = raw.strip().strip('"').replace("\\", "/")
        if cleaned.startswith(("a/", "b/")):
            cleaned = cleaned[2:]
        if not cleaned or cleaned == "/dev/null" or cleaned == "dev/null":
            return
        if (
            "repoforge_agent_" in cleaned
            or cleaned.startswith("/")
            or re.match(r"^[A-Za-z]:/", cleaned)
        ):
            return
        if cleaned not in files:
            files.append(cleaned)

    for line in patch.splitlines():
        git_match = _DIFF_GIT_RE.match(line)
        if git_match:
            _add_candidate(git_match.group(1))
            _add_candidate(git_match.group(2))
            continue
        header_match = _DIFF_HEADER_RE.match(line)
        if header_match:
            _add_candidate(header_match.group(1))

    return files


def _assess_task_correctness(
    agent_result: AgentResult,
    verification_report: VerificationReport | None,
    verification_status: VerificationStatus,
) -> TaskCorrectnessStatus:
    if agent_result.status is not AgentExecutionStatus.SUCCEEDED:
        return TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED
    if verification_report is None or verification_status is VerificationStatus.ERROR:
        return TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED
    if (
        verification_status is VerificationStatus.FAILED
        or verification_report.execution_status is StageStatus.FAILED
    ):
        return TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED
    if verification_report.execution_status in {
        StageStatus.SKIPPED,
        StageStatus.BLOCKED,
        StageStatus.UNSUPPORTED,
    }:
        return TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED
    if verification_report.execution_status is StageStatus.PASSED:
        return TaskCorrectnessStatus.NOT_VERIFIED_BASELINE_ONLY
    return TaskCorrectnessStatus.REQUIRES_HUMAN_REVIEW


def _skip_reason(verification_report: VerificationReport | None) -> str | None:
    if verification_report is None:
        return None
    if verification_report.metadata.get("execute_requested") is False:
        return "Execution disabled by configuration (execute_verification=False)."
    if verification_report.sandbox_status is SandboxStatus.UNAVAILABLE:
        return "Docker sandbox is unavailable; isolated test execution was skipped."
    if verification_report.test_discovery_status is TestDiscoveryStatus.NONE_FOUND:
        return "No supported runnable tests were discovered in the repository."
    if verification_report.test_discovery_status is TestDiscoveryStatus.UNSUPPORTED:
        return "Repository test runner is unsupported in the sandbox."
    if verification_report.execution_status in {
        StageStatus.SKIPPED,
        StageStatus.BLOCKED,
        StageStatus.UNSUPPORTED,
    }:
        return "Test execution was skipped."
    return None


def _build_human_review_note(
    agent_result: AgentResult,
    verification_report: VerificationReport | None,
    verification_status: VerificationStatus,
) -> str:
    if agent_result.status is not AgentExecutionStatus.SUCCEEDED:
        return (
            "Agent execution did not succeed; verification was skipped and task correctness "
            "is not established. Review agent diagnostics manually."
        )
    if verification_report is None or verification_status is VerificationStatus.ERROR:
        return (
            "Independent verification could not complete; task correctness is not established "
            "and requires manual review."
        )
    if (
        verification_status is VerificationStatus.FAILED
        or verification_report.execution_status is StageStatus.FAILED
    ):
        return (
            "Independent verification failed (static checks or baseline tests failed); "
            "review failure details and the resulting patch manually."
        )
    reason = _skip_reason(verification_report)
    if reason is not None:
        return (
            f"{reason} Static checks alone do not prove that natural-language acceptance "
            "criteria are satisfied; human review is required."
        )
    return (
        "Baseline repository tests passed, but they do not prove that natural-language "
        "acceptance criteria are satisfied; review the task outcome manually."
    )


def _strip_temp_workspace_paths(text: str) -> str:
    return _TEMP_WORKSPACE_RE.sub("", text)


def _summarize_markdown_stdout(stdout: str, max_chars: int = _MARKDOWN_STDOUT_LIMIT) -> list[str]:
    if not stdout.strip():
        return ["No stdout captured."]

    last_agent_message: str | None = None
    non_json_lines: list[str] = []
    saw_json_event = False

    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            non_json_lines.append(line)
            continue

        if isinstance(event, dict) and isinstance(event.get("type"), str):
            saw_json_event = True
            item = event.get("item")
            if (
                event.get("type") == "item.completed"
                and isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                last_agent_message = item["text"].strip()
        else:
            non_json_lines.append(line)

    if saw_json_event:
        if last_agent_message:
            rendered = _strip_temp_workspace_paths(last_agent_message)
        elif non_json_lines:
            rendered = _strip_temp_workspace_paths("\n".join(non_json_lines))
        else:
            rendered = "Codex emitted JSONL events without a final agent message; see JSON report."
    else:
        rendered = _strip_temp_workspace_paths(stdout)

    if len(rendered) > max_chars:
        rendered = (
            rendered[:max_chars].rstrip()
            + "\n...[truncated for Markdown readability; full stdout is preserved in JSON]"
        )

    return [f"    {line}" for line in rendered.splitlines()]


class AgentEvaluationReport(BaseModel):
    """Unified agent, verification, and review record for one coding task."""

    evaluation_id: str
    run_id: str
    timestamp_utc: str
    repository_identifier: str
    baseline_commit: str
    task_id: str
    task_title: str
    changed_files: list[str] = Field(default_factory=list)
    agent_result: AgentResult
    verification_status: VerificationStatus
    verification_report: VerificationReport | None = None
    verification_detail: str | None = None
    overall_status: EvaluationStatus
    task_correctness_status: TaskCorrectnessStatus = TaskCorrectnessStatus.REQUIRES_HUMAN_REVIEW
    human_review_required: bool = True
    human_review_note: str = (
        "Baseline repository tests do not prove that natural-language acceptance criteria "
        "are satisfied; review the task outcome manually."
    )
    cleanup_warning: str | None = None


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

    workspace = RepositoryWorkspace(repository_path)
    cleanup_warning: str | None = None
    report: AgentEvaluationReport | None = None
    try:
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

        task_correctness = _assess_task_correctness(
            agent_result=agent_result,
            verification_report=verification_report,
            verification_status=verification_status,
        )
        review_note = _build_human_review_note(
            agent_result=agent_result,
            verification_report=verification_report,
            verification_status=verification_status,
        )
        changed_files = _extract_changed_files(agent_result.patch)

        report = AgentEvaluationReport(
            evaluation_id=f"evaluation-{uuid4().hex[:12]}",
            run_id=resolved_run_id,
            timestamp_utc=datetime.now(UTC).isoformat(),
            repository_identifier=workspace.repository_path.name,
            baseline_commit=workspace.baseline_commit,
            task_id=task.task_id,
            task_title=task.title,
            changed_files=changed_files,
            agent_result=agent_result,
            verification_status=verification_status,
            verification_report=verification_report,
            verification_detail=verification_detail,
            overall_status=overall_status,
            task_correctness_status=task_correctness,
            # M9 checks repository structure and baseline tests, not natural-language
            # acceptance criteria, so each task outcome still needs human review.
            human_review_required=True,
            human_review_note=review_note,
        )
    finally:
        try:
            workspace.cleanup()
        except WorkspaceCleanupError as exc:
            if report is None:
                raise
            cleanup_warning = str(exc)

    if cleanup_warning is not None:
        return report.model_copy(update={"cleanup_warning": cleanup_warning})
    return report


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
    changed_files = report.changed_files or _extract_changed_files(report.agent_result.patch)
    stdout_lines = _summarize_markdown_stdout(report.agent_result.stdout)

    lines = [
        "# RepoForge Agent Evaluation",
        "",
        f"- **Evaluation ID:** `{report.evaluation_id}`",
        f"- **Run ID:** `{report.run_id}`",
        f"- **Timestamp (UTC):** {report.timestamp_utc}",
        f"- **Repository:** `{report.repository_identifier}`",
        f"- **Baseline commit:** `{report.baseline_commit}`",
        f"- **Task:** `{report.task_id}` — {report.task_title}",
        f"- **Overall status:** `{report.overall_status.value}`",
        f"- **Agent status:** `{report.agent_result.status.value}`",
        f"- **Verification status:** `{report.verification_status.value}`",
        f"- **Task correctness status:** `{report.task_correctness_status.value}`",
        f"- **Human review required:** {report.human_review_required}",
        "",
        "## Changed files",
        "",
        *(
            [f"- `{path}`" for path in changed_files]
            if changed_files
            else ["No changed files detected."]
        ),
        "",
        "## Agent execution",
        "",
        f"- Duration (s): {report.agent_result.duration_seconds}",
        f"- Error type: {report.agent_result.error_type or 'None'}",
        f"- Error: {report.agent_result.error_message or 'None'}",
        "",
        "### stdout",
        "",
        *stdout_lines,
        "",
        "### stderr",
        "",
        *(
            [f"    {line}" for line in report.agent_result.stderr.splitlines()]
            if report.agent_result.stderr.strip()
            else ["No stderr captured."]
        ),
        "",
        "## Verification",
        "",
        *verification_lines,
        "",
        "## Human review",
        "",
        report.human_review_note,
        "",
        *(
            [
                "## Cleanup warning",
                "",
                report.cleanup_warning,
                "",
            ]
            if report.cleanup_warning
            else []
        ),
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

    frameworks = ", ".join(verification.discovered_test_frameworks) or "None"
    approved_cmds = (
        ", ".join(" ".join([c.executable, *c.args]) for c in verification.approved_commands)
        or "None"
    )
    executed_cmds = (
        ", ".join(" ".join([c.executable, *c.args]) for c in verification.executed_commands)
        or "None"
    )
    skip_reason = _skip_reason(verification)

    lines = [
        f"- Test discovery: `{verification.test_discovery_status.value}`",
        f"- Discovered test frameworks: {frameworks}",
        f"- Approved commands (available checks): {approved_cmds}",
        f"- Executed commands (executed checks): {executed_cmds}",
        f"- Sandbox: `{verification.sandbox_status.value}`",
        f"- Execution: `{verification.execution_status.value}`",
        f"- Behavioral assessment: `{verification.behavioral_verification_status.value}`",
        f"- Schema valid: {verification.schema_valid}",
        f"- Evidence valid: {verification.evidence_valid}",
        f"- Exit code: {verification.exit_code}",
        f"- Duration (s): {verification.duration_seconds}",
    ]
    if skip_reason is not None:
        lines.append(f"- Skipped execution reason: {skip_reason}")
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
