import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from repoforge.agents import AgentAdapter, AgentExecutionStatus, AgentInput, AgentResult
from repoforge.evaluation import (
    AgentEvaluationReport,
    EvaluationStatus,
    TaskCorrectnessStatus,
    _build_human_review_note,
    _extract_changed_files,
    _skip_reason,
    evaluate_task,
    export_evaluation_reports,
)
from repoforge.task_generation.schemas import CodingTask
from repoforge.verification import (
    BehavioralStatus,
    CommandSpec,
    SandboxStatus,
    StageStatus,
    TestDiscoveryStatus,
    VerificationReport,
    VerificationStatus,
)
from repoforge.verification.models import ExecutionResult


def _task() -> CodingTask:
    return CodingTask(
        task_id="RF-EVAL-001",
        title="Validate application payloads",
        description="Reject empty payloads before the service handles the request.",
        difficulty="medium",
        relevant_files=["app.py"],
        requirements=["Reject an empty payload before processing."],
        acceptance_criteria=[
            {"description": "Empty payloads raise a validation error."},
            {"description": "Valid payloads continue through processing."},
        ],
        test_scenarios=["Submit an empty payload.", "Submit a valid payload."],
    )


def _repository(path: Path) -> Path:
    path.mkdir()
    (path / "app.py").write_text("def process(payload):\n    return payload\n", encoding="utf-8")
    for args in (
        ["init", "--quiet"],
        ["config", "user.email", "test@example.invalid"],
        ["config", "user.name", "RepoForge Test"],
        ["add", "app.py"],
        ["commit", "--quiet", "-m", "initial"],
    ):
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)
    return path


def _verification(
    status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
    requires_human_review=True,
) -> VerificationReport:
    return VerificationReport(
        verification_id="verify-test",
        repository_identifier="repo",
        task_id="RF-EVAL-001",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        verification_status=status,
        schema_valid=True,
        evidence_valid=True,
        test_discovery_status=TestDiscoveryStatus.FOUND,
        sandbox_status=SandboxStatus.AVAILABLE,
        execution_status=StageStatus.PASSED,
        behavioral_verification_status=BehavioralStatus.REQUIRES_HUMAN_REVIEW,
        stdout_summary="baseline tests passed",
        stderr_summary="sandbox diagnostic",
        failure_details=["Acceptance criteria require human review."],
        warnings=["Baseline tests are not task-specific."],
        requires_human_review=requires_human_review,
    )


class _FakeAdapter(AgentAdapter):
    def __init__(self, result: AgentResult):
        self.result = result
        self.input: AgentInput | None = None

    async def run(self, agent_input: AgentInput) -> AgentResult:
        self.input = agent_input
        if self.result.status is AgentExecutionStatus.SUCCEEDED:
            (agent_input.workspace_path / "app.py").write_text(
                "def process(payload):\n"
                "    if not payload:\n"
                "        raise ValueError()\n"
                "    return payload\n",
                encoding="utf-8",
            )
        return self.result


def test_evaluation_runs_agent_and_verification_in_isolated_workspace(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    baseline_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    original = (repository / "app.py").read_text(encoding="utf-8")
    task = _task()
    adapter = _FakeAdapter(
        AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            patch="diff --git a/app.py b/app.py\n",
            stdout="completed",
            duration_seconds=1.5,
        )
    )
    verified: dict[str, object] = {}

    def fake_verify_repository(**kwargs):
        verified.update(kwargs)
        task_data = json.loads(Path(kwargs["task_file"]).read_text(encoding="utf-8"))
        assert task_data == task.model_dump(mode="json")
        assert Path(kwargs["repository_path"]) == adapter.input.workspace_path
        assert (Path(kwargs["repository_path"]) / "app.py").read_text() != original
        return _verification()

    monkeypatch.setattr("repoforge.evaluation.verify_repository", fake_verify_repository)
    report = asyncio.run(evaluate_task(repository, task, adapter=adapter, run_id="run-1"))

    assert report.agent_result.status is AgentExecutionStatus.SUCCEEDED
    assert report.agent_result.duration_seconds == 1.5
    assert report.agent_result.patch.startswith("diff --git")
    assert report.baseline_commit == baseline_commit
    assert report.verification_status is VerificationStatus.REQUIRES_HUMAN_REVIEW
    assert report.overall_status is EvaluationStatus.REQUIRES_HUMAN_REVIEW
    assert report.human_review_required is True
    assert verified["execute"] is True
    assert (repository / "app.py").read_text(encoding="utf-8") == original
    assert adapter.input is not None
    assert not adapter.input.workspace_path.exists()


@pytest.mark.parametrize("status", [AgentExecutionStatus.FAILED, AgentExecutionStatus.TIMED_OUT])
def test_failed_agent_skips_verification_and_preserves_diagnostics(tmp_path, monkeypatch, status):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(
        AgentResult(
            status=status,
            stdout="partial stdout",
            stderr="partial stderr",
            patch="partial patch",
            duration_seconds=2.0,
            error_message="execution stopped",
            error_type="ProcessError",
        )
    )
    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: pytest.fail("verification must be skipped after agent failure"),
    )

    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))

    assert report.agent_result.stdout == "partial stdout"
    assert report.agent_result.stderr == "partial stderr"
    assert report.agent_result.patch == "partial patch"
    assert report.verification_status is VerificationStatus.SKIPPED
    assert report.verification_detail == "Skipped because agent execution did not succeed."
    assert report.verification_report is None
    assert report.overall_status is EvaluationStatus.FAILED
    assert adapter.input is not None
    assert not adapter.input.workspace_path.exists()


def test_verification_exception_is_reported_and_workspace_is_cleaned(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(AgentResult(status=AgentExecutionStatus.SUCCEEDED))

    def fail_verification(**kwargs):
        raise RuntimeError("internal test detail")

    monkeypatch.setattr("repoforge.evaluation.verify_repository", fail_verification)
    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))

    assert report.verification_status is VerificationStatus.ERROR
    assert report.verification_detail == "Verification raised an exception (RuntimeError)."
    assert "internal test detail" not in report.model_dump_json()
    assert report.overall_status is EvaluationStatus.FAILED
    assert adapter.input is not None
    assert not adapter.input.workspace_path.exists()


def test_agent_exception_is_reported_and_workspace_is_cleaned(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")

    class RaisingAdapter(AgentAdapter):
        input: AgentInput | None = None

        async def run(self, agent_input: AgentInput) -> AgentResult:
            self.input = agent_input
            raise RuntimeError("private execution detail")

    adapter = RaisingAdapter()
    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: pytest.fail("verification must be skipped after agent exception"),
    )

    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))

    assert report.agent_result.status is AgentExecutionStatus.FAILED
    assert report.agent_result.error_type == "RuntimeError"
    assert report.agent_result.error_message == "The agent adapter raised an exception."
    assert report.verification_status is VerificationStatus.SKIPPED
    assert report.overall_status is EvaluationStatus.FAILED
    assert adapter.input is not None
    assert not adapter.input.workspace_path.exists()


def test_failed_verification_fails_overall_evaluation(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(AgentResult(status=AgentExecutionStatus.SUCCEEDED))
    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: _verification(VerificationStatus.FAILED),
    )

    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))

    assert report.agent_result.status is AgentExecutionStatus.SUCCEEDED
    assert report.verification_status is VerificationStatus.FAILED
    assert report.overall_status is EvaluationStatus.FAILED
    assert report.human_review_required is True


def test_successful_automation_still_requires_review_of_acceptance_criteria(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(AgentResult(status=AgentExecutionStatus.SUCCEEDED))
    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: _verification(VerificationStatus.PASSED, requires_human_review=False),
    )

    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))

    assert report.overall_status is EvaluationStatus.PASSED
    assert report.human_review_required is True
    assert "do not prove" in report.human_review_note


def test_export_writes_unified_json_and_markdown(tmp_path):
    report = AgentEvaluationReport(
        evaluation_id="evaluation-test",
        run_id="run-test",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate application payloads",
        agent_result=AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            stdout="partial output",
            patch="diff --git a/app.py b/app.py",
            duration_seconds=4.0,
        ),
        verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
        verification_report=_verification(),
        overall_status=EvaluationStatus.REQUIRES_HUMAN_REVIEW,
    )

    files = export_evaluation_reports(report, tmp_path / "reports")

    json_report = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    markdown = Path(files["markdown"]).read_text(encoding="utf-8")
    assert json_report["baseline_commit"] == "abc123"
    assert json_report["agent_result"]["stdout"] == "partial output"
    assert json_report["verification_status"] == "requires_human_review"
    assert "**Overall status:** `requires_human_review`" in markdown
    assert "**Human review required:** True" in markdown
    assert "baseline tests passed" in markdown
    assert "Acceptance criteria require human review." in markdown
    assert "diff --git a/app.py b/app.py" in markdown
    assert "**Timestamp (UTC):** 2026-01-01T00:00:00+00:00" in markdown
    assert "**Task correctness status:** `requires_human_review`" in markdown


def test_changed_file_extraction_handles_added_deleted_empty_and_missing():
    assert _extract_changed_files(None) == []
    assert _extract_changed_files("   \n") == []

    patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n-a\n+b\n"
        "diff --git a/src/new_file.py b/src/new_file.py\n"
        "--- /dev/null\n"
        "+++ b/src/new_file.py\n"
        "@@ -0,0 +1 @@\n+x = 1\n"
        "diff --git a/src/old_file.py b/src/old_file.py\n"
        "--- a/src/old_file.py\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n-y = 2\n"
        "--- a/C:/Users/me/AppData/Local/Temp/repoforge_agent_123/workspace/src/leak.py\n"
    )
    extracted = _extract_changed_files(patch)
    assert extracted == ["src/app.py", "src/new_file.py", "src/old_file.py"]
    assert "/dev/null" not in extracted
    assert "dev/null" not in extracted


def test_execution_disabled_reports_accurate_skip_reason_and_status(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(
        AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            patch="diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n",
        )
    )
    cmd = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )

    def fake_verify(**kwargs):
        return VerificationReport(
            verification_id="verify-noexec",
            repository_identifier="python_service",
            task_id="RF-EVAL-001",
            timestamp_utc="2026-01-01T00:00:00+00:00",
            verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
            schema_valid=True,
            evidence_valid=True,
            test_discovery_status=TestDiscoveryStatus.FOUND,
            sandbox_status=SandboxStatus.SKIPPED,
            execution_status=StageStatus.SKIPPED,
            behavioral_verification_status=BehavioralStatus.NOT_EXECUTED,
            discovered_test_frameworks=["pytest"],
            approved_commands=[cmd],
            executed_commands=[],
            requires_human_review=True,
            metadata={"execute_requested": False},
        )

    monkeypatch.setattr("repoforge.evaluation.verify_repository", fake_verify)
    report = asyncio.run(
        evaluate_task(repository, _task(), adapter=adapter, execute_verification=False)
    )

    assert report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED
    assert "execute_verification=False" in report.human_review_note
    assert "Baseline repository tests passed" not in report.human_review_note
    assert report.changed_files == ["app.py"]

    files = export_evaluation_reports(report, tmp_path / "out")
    md = Path(files["markdown"]).read_text(encoding="utf-8")
    assert "Execution disabled by configuration" in md
    assert "Approved commands (available checks): python -m pytest -q" in md
    assert "Executed commands (executed checks): None" in md
    assert "- `app.py`" in md


def test_docker_unavailable_reports_accurate_skip_reason(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(AgentResult(status=AgentExecutionStatus.SUCCEEDED))

    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: VerificationReport(
            verification_id="verify-nodocker",
            repository_identifier="repo",
            task_id="RF-EVAL-001",
            timestamp_utc="2026-01-01T00:00:00+00:00",
            verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
            schema_valid=True,
            evidence_valid=True,
            test_discovery_status=TestDiscoveryStatus.FOUND,
            sandbox_status=SandboxStatus.UNAVAILABLE,
            execution_status=StageStatus.SKIPPED,
            behavioral_verification_status=BehavioralStatus.NOT_EXECUTED,
            discovered_test_frameworks=["pytest"],
            requires_human_review=True,
            metadata={"execute_requested": True},
        ),
    )

    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))
    assert report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED
    assert "Docker sandbox is unavailable" in report.human_review_note
    assert "Baseline repository tests passed" not in report.human_review_note


def test_agent_failure_sets_not_verified_agent_failed_status(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(
        AgentResult(
            status=AgentExecutionStatus.FAILED,
            error_message="boom",
            error_type="ProcessError",
        )
    )
    monkeypatch.setattr("repoforge.evaluation.verify_repository", lambda **kwargs: None)
    report = asyncio.run(evaluate_task(repository, _task(), adapter=adapter))
    assert report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED
    assert "Agent execution did not succeed" in report.human_review_note


def test_markdown_stdout_prefers_codex_message_and_bounds_raw_output_while_json_keeps_full(
    tmp_path,
):
    long_raw = "RAW_LOG " * 300
    jsonl_stdout = (
        json.dumps({"type": "thread.started", "thread_id": "t1"})
        + "\n"
        + json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": (
                        "Updated [src/orders.py](/C:/Users/me/AppData/Local/Temp/"
                        "repoforge_agent_xyz/workspace/src/orders.py) cleanly."
                    ),
                },
            }
        )
        + "\n"
    )
    report = AgentEvaluationReport(
        evaluation_id="evaluation-msg",
        run_id="run-msg",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate application payloads",
        changed_files=["src/orders.py"],
        agent_result=AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            stdout=jsonl_stdout,
        ),
        verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
        overall_status=EvaluationStatus.REQUIRES_HUMAN_REVIEW,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED,
    )
    files = export_evaluation_reports(report, tmp_path / "msg_reports")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")

    assert json_data["agent_result"]["stdout"] == jsonl_stdout
    assert "Updated [src/orders.py](src/orders.py) cleanly." in md_text
    assert "repoforge_agent_xyz" not in md_text

    # Also verify non-JSON lengthy stdout is bounded in Markdown but full in JSON
    long_report = report.model_copy(
        update={
            "agent_result": AgentResult(
                status=AgentExecutionStatus.SUCCEEDED,
                stdout=long_raw,
            )
        }
    )
    long_files = export_evaluation_reports(long_report, tmp_path / "long_reports")
    long_json = json.loads(Path(long_files["json"]).read_text(encoding="utf-8"))
    long_md = Path(long_files["markdown"]).read_text(encoding="utf-8")
    assert long_json["agent_result"]["stdout"] == long_raw
    assert "truncated for Markdown readability" in long_md


def test_evaluate_task_preserves_report_when_workspace_cleanup_fails(tmp_path, monkeypatch):
    from repoforge.agents.workspace import RepositoryWorkspace, WorkspaceCleanupError

    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(
        AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            patch="diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n",
        )
    )

    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: VerificationReport(
            verification_id="verify-cleanup",
            repository_identifier="python_service",
            task_id="RF-EVAL-001",
            timestamp_utc="2026-01-01T00:00:00+00:00",
            verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
            schema_valid=True,
            evidence_valid=True,
            test_discovery_status=TestDiscoveryStatus.FOUND,
            sandbox_status=SandboxStatus.SKIPPED,
            execution_status=StageStatus.SKIPPED,
            behavioral_verification_status=BehavioralStatus.NOT_EXECUTED,
            discovered_test_frameworks=["pytest"],
            requires_human_review=True,
            metadata={"execute_requested": False},
        ),
    )

    def fail_cleanup(self):
        raise WorkspaceCleanupError(
            "Could not clean workspace C:\\temp\\workspace: [WinError 5] Access is denied: "
            ".pytest_cache"
        )

    monkeypatch.setattr(RepositoryWorkspace, "cleanup", fail_cleanup)

    report = asyncio.run(
        evaluate_task(repository, _task(), adapter=adapter, execute_verification=False)
    )
    assert report.agent_result.status is AgentExecutionStatus.SUCCEEDED
    assert report.overall_status is EvaluationStatus.REQUIRES_HUMAN_REVIEW
    assert report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED
    assert report.cleanup_warning is not None
    assert "Access is denied" in report.cleanup_warning

    files = export_evaluation_reports(report, tmp_path / "cleanup_out")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")
    assert json_data["cleanup_warning"] == report.cleanup_warning
    assert "## Cleanup warning" in md_text
    assert "Access is denied" in md_text


def test_changed_file_extraction_ignores_hunk_lines_and_handles_quoted_paths():
    from repoforge.evaluation import _extract_changed_files

    patch = (
        "diff --git a/src/query.sql b/src/query.sql\n"
        "--- a/src/query.sql\n"
        "+++ b/src/query.sql\n"
        "@@ -1,2 +1,2 @@\n"
        "--- old sql comment\n"
        "+++ new sql comment\n"
        'diff --git "a/docs/my file.md" "b/docs/my file.md"\n'
        "Binary files differ\n"
    )
    assert _extract_changed_files(patch) == ["src/query.sql", "docs/my file.md"]


def test_evaluate_task_cancelled_adapter_and_cancelled_status(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")

    class _CancellingAdapter(AgentAdapter):
        async def run(self, agent_input: AgentInput) -> AgentResult:
            raise asyncio.CancelledError()

    def _fail_if_called(**kwargs):
        raise AssertionError("Verification should be skipped when agent is cancelled")

    monkeypatch.setattr("repoforge.evaluation.verify_repository", _fail_if_called)

    report_exc = asyncio.run(
        evaluate_task(repository, _task(), adapter=_CancellingAdapter(), execute_verification=True)
    )
    assert report_exc.agent_result.status is AgentExecutionStatus.CANCELLED
    assert report_exc.overall_status is EvaluationStatus.FAILED
    assert report_exc.verification_status is VerificationStatus.SKIPPED
    assert report_exc.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED

    cancelled_adapter = _FakeAdapter(
        AgentResult(
            status=AgentExecutionStatus.CANCELLED,
            error_message="Cancelled by caller",
            error_type="CancelledError",
        )
    )
    report_status = asyncio.run(
        evaluate_task(repository, _task(), adapter=cancelled_adapter, execute_verification=True)
    )
    assert report_status.agent_result.status is AgentExecutionStatus.CANCELLED
    assert report_status.overall_status is EvaluationStatus.FAILED
    assert report_status.verification_status is VerificationStatus.SKIPPED
    assert report_status.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED


def test_task_correctness_baseline_only_and_execution_failed(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "source")
    adapter = _FakeAdapter(AgentResult(status=AgentExecutionStatus.SUCCEEDED))

    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: _verification(status=VerificationStatus.REQUIRES_HUMAN_REVIEW),
    )
    passed_report = asyncio.run(
        evaluate_task(repository, _task(), adapter=adapter, execute_verification=True)
    )
    assert passed_report.verification_report is not None
    assert passed_report.verification_report.execution_status is StageStatus.PASSED
    assert passed_report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_BASELINE_ONLY

    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: _verification(status=VerificationStatus.ERROR).model_copy(
            update={"execution_status": StageStatus.ERROR}
        ),
    )
    error_report = asyncio.run(
        evaluate_task(repository, _task(), adapter=adapter, execute_verification=True)
    )
    assert error_report.overall_status is EvaluationStatus.FAILED
    assert (
        error_report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED
    )

    monkeypatch.setattr(
        "repoforge.evaluation.verify_repository",
        lambda **kwargs: _verification(status=VerificationStatus.FAILED).model_copy(
            update={"execution_status": StageStatus.FAILED}
        ),
    )
    failed_report = asyncio.run(
        evaluate_task(repository, _task(), adapter=adapter, execute_verification=True)
    )
    assert failed_report.overall_status is EvaluationStatus.FAILED
    assert (
        failed_report.task_correctness_status is TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED
    )


def test_skip_reason_and_human_review_note_for_missing_deps_and_blocked():
    cmd = CommandSpec(
        executable="python",
        args=["-m", "pytest", "-q"],
        framework="pytest",
        language="Python",
        docker_image="python:3.11-slim",
    )
    missing_deps_report = _verification(status=VerificationStatus.REQUIRES_HUMAN_REVIEW).model_copy(
        update={
            "execution_status": StageStatus.SKIPPED,
            "behavioral_verification_status": BehavioralStatus.NOT_EXECUTED,
            "execution_results": [
                ExecutionResult(
                    command=cmd,
                    execution_status=StageStatus.SKIPPED,
                    missing_dependencies=True,
                )
            ],
        }
    )
    expected_deps_reason = "Sandbox execution skipped because required dependencies are missing."
    assert _skip_reason(missing_deps_report) == expected_deps_reason
    deps_note = _build_human_review_note(
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch="diff --git a/a.py b/a.py\n"),
        missing_deps_report,
        VerificationStatus.REQUIRES_HUMAN_REVIEW,
    )
    assert expected_deps_reason in deps_note

    blocked_report = _verification(status=VerificationStatus.BLOCKED).model_copy(
        update={
            "execution_status": StageStatus.BLOCKED,
            "behavioral_verification_status": BehavioralStatus.NOT_EXECUTED,
        }
    )
    expected_blocked_reason = "Test execution was blocked by sandbox policy."
    assert _skip_reason(blocked_report) == expected_blocked_reason
    blocked_note = _build_human_review_note(
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch="diff --git a/a.py b/a.py\n"),
        blocked_report,
        VerificationStatus.BLOCKED,
    )
    assert expected_blocked_reason in blocked_note


def test_human_review_note_distinguishes_patch_none_and_empty_patch():
    verification = _verification(status=VerificationStatus.REQUIRES_HUMAN_REVIEW)

    note_none = _build_human_review_note(
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch=None),
        verification,
        VerificationStatus.REQUIRES_HUMAN_REVIEW,
    )
    assert "patch=None" in note_none
    assert 'patch=""' not in note_none

    note_empty = _build_human_review_note(
        AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch=""),
        verification,
        VerificationStatus.REQUIRES_HUMAN_REVIEW,
    )
    assert 'patch=""' in note_empty
    assert "patch=None" not in note_empty


def test_export_strips_temp_workspace_paths_from_markdown_but_keeps_json_verbatim(tmp_path):
    raw_stderr = (
        r"Error in C:\Users\tester\AppData\Local\Temp\repoforge_agent_abc123\workspace\src\app.py"
    )
    raw_cleanup = (
        r"Could not clean C:\Users\tester\AppData\Local\Temp\repoforge_agent_abc123\workspace"
    )
    report = AgentEvaluationReport(
        evaluation_id="evaluation-temp-path",
        run_id="eval-temp-path",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="python_service",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate application payloads",
        changed_files=[],
        agent_result=AgentResult(
            status=AgentExecutionStatus.FAILED,
            stderr=raw_stderr,
            error_message="Agent failed",
            error_type="ProcessError",
            duration_seconds=0.5,
        ),
        verification_status=VerificationStatus.SKIPPED,
        overall_status=EvaluationStatus.FAILED,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED,
        cleanup_warning=raw_cleanup,
    )

    files = export_evaluation_reports(report, tmp_path / "strip_out")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")

    assert json_data["agent_result"]["stderr"] == raw_stderr
    assert json_data["cleanup_warning"] == raw_cleanup
    assert "repoforge_agent_" not in md_text
    assert r"C:\Users\tester" not in md_text
    assert r"Error in src\app.py" in md_text


# ---------------------------------------------------------------------------
# M13.3 Regression tests
# ---------------------------------------------------------------------------


def _make_execution_result(
    status: StageStatus = StageStatus.PASSED,
    exit_code: int | None = 0,
    missing_dependencies: bool = False,
) -> ExecutionResult:
    return ExecutionResult(
        command=CommandSpec(
            executable="pytest",
            args=[],
            framework="pytest",
            language="Python",
            docker_image="python:3.11-slim",
        ),
        execution_status=status,
        exit_code=exit_code,
        missing_dependencies=missing_dependencies,
    )


def _make_verification_report(**overrides) -> VerificationReport:
    base = dict(
        verification_id="verify-m133",
        repository_identifier="repo",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
        test_discovery_status=TestDiscoveryStatus.FOUND,
        sandbox_status=SandboxStatus.AVAILABLE,
        execution_status=StageStatus.SKIPPED,
        behavioral_verification_status=BehavioralStatus.NOT_EXECUTED,
        requires_human_review=True,
    )
    base.update(overrides)
    return VerificationReport(**base)


def test_temp_path_with_spaces_stripped_in_markdown_but_preserved_in_json(tmp_path):
    """Paths with spaces before repoforge_agent_* must be stripped from Markdown only."""
    raw_stderr = "Error in /tmp/My Folder With Spaces/repoforge_agent_abc999/workspace/src/app.py"
    raw_cleanup = (
        r"Could not clean C:\Users\My Name\AppData\Local\Temp\repoforge_agent_abc999\workspace"
        ": [WinError 5]"
    )
    report = AgentEvaluationReport(
        evaluation_id="evaluation-spaced-path",
        run_id="eval-spaced-path",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="python_service",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate application payloads",
        changed_files=[],
        agent_result=AgentResult(
            status=AgentExecutionStatus.FAILED,
            stderr=raw_stderr,
            error_message="Agent failed",
            error_type="ProcessError",
            duration_seconds=0.5,
        ),
        verification_status=VerificationStatus.SKIPPED,
        overall_status=EvaluationStatus.FAILED,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED,
        cleanup_warning=raw_cleanup,
    )

    files = export_evaluation_reports(report, tmp_path / "spaced_out")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")

    assert json_data["agent_result"]["stderr"] == raw_stderr
    assert json_data["cleanup_warning"] == raw_cleanup
    assert "repoforge_agent_" not in md_text
    assert "/tmp/My Folder With Spaces" not in md_text
    assert r"C:\Users\My Name" not in md_text
    assert "Error in src/app.py" in md_text
    assert "Could not clean : [WinError 5]" in md_text


def test_repoforge_task_prefix_stripped_in_markdown(tmp_path):
    """Paths with repoforge_task_* prefix must be redacted without harming relative paths."""
    from repoforge.evaluation import _strip_temp_workspace_paths

    win_task = r"Error: C:\Users\dev\AppData\Local\Temp\repoforge_task_abcdef\data.json"
    win_result = _strip_temp_workspace_paths(win_task)
    assert "repoforge_task_" not in win_result
    assert r"C:\Users\dev" not in win_result
    assert win_result == "Error: data.json"

    posix_task = "Error: /tmp/My Folder/repoforge_task_abcdef/workspace/data.json"
    posix_result = _strip_temp_workspace_paths(posix_task)
    assert "repoforge_task_" not in posix_result
    assert "/tmp/My Folder" not in posix_result
    assert posix_result == "Error: data.json"

    # Relative paths must not be altered.
    rel_path = "Error in src/repoforge_agent_abc123/workspace/app.py"
    assert _strip_temp_workspace_paths(rel_path) == rel_path


def test_skip_reason_missing_deps_takes_precedence_over_sandbox_unavailable():
    """`missing_dependencies` must be diagnosed before generic sandbox unavailability."""
    result = _make_execution_result(
        status=StageStatus.SKIPPED,
        exit_code=None,
        missing_dependencies=True,
    )
    report = _make_verification_report(
        sandbox_status=SandboxStatus.UNAVAILABLE,
        execution_status=StageStatus.SKIPPED,
        execution_results=[result],
    )
    reason = _skip_reason(report)
    assert reason is not None
    assert "dependencies" in reason.lower()
    assert "Docker sandbox" not in reason


def test_skip_reason_sandbox_unavailable_shown_when_no_missing_deps():
    """When sandbox is UNAVAILABLE and no missing deps, reason names Docker."""
    report = _make_verification_report(
        sandbox_status=SandboxStatus.UNAVAILABLE,
        execution_status=StageStatus.SKIPPED,
    )
    reason = _skip_reason(report)
    assert reason is not None
    assert "Docker" in reason


def test_verification_markdown_does_not_show_skip_reason_for_failed_execution(tmp_path):
    """Skip reason must NOT appear in Markdown when execution_status is FAILED."""
    result = _make_execution_result(
        status=StageStatus.FAILED, exit_code=1, missing_dependencies=True
    )
    verification = _make_verification_report(
        execution_status=StageStatus.FAILED,
        verification_status=VerificationStatus.FAILED,
        execution_results=[result],
    )
    report = AgentEvaluationReport(
        evaluation_id="eval-md-failed",
        run_id="eval-md-failed",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate payloads",
        changed_files=[],
        agent_result=AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            duration_seconds=1.0,
        ),
        verification_status=VerificationStatus.FAILED,
        overall_status=EvaluationStatus.FAILED,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED,
        verification_report=verification,
    )
    export_evaluation_reports(report, tmp_path / "md_failed_out")
    md_text = (tmp_path / "md_failed_out" / "evaluation_report.md").read_text(encoding="utf-8")
    assert "Skipped execution reason:" not in md_text


def test_verification_markdown_shows_skip_reason_for_skipped_execution(tmp_path):
    """Skip reason SHOULD appear in Markdown when execution_status is SKIPPED."""
    verification = _make_verification_report(
        execution_status=StageStatus.SKIPPED,
        sandbox_status=SandboxStatus.UNAVAILABLE,
    )
    report = AgentEvaluationReport(
        evaluation_id="eval-md-skipped",
        run_id="eval-md-skipped",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-EVAL-001",
        task_title="Validate payloads",
        changed_files=[],
        agent_result=AgentResult(
            status=AgentExecutionStatus.SUCCEEDED,
            duration_seconds=1.0,
        ),
        verification_status=VerificationStatus.SKIPPED,
        overall_status=EvaluationStatus.REQUIRES_HUMAN_REVIEW,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED,
        verification_report=verification,
    )
    export_evaluation_reports(report, tmp_path / "md_skipped_out")
    md_text = (tmp_path / "md_skipped_out" / "evaluation_report.md").read_text(encoding="utf-8")
    assert "Skipped execution reason:" in md_text


# ---------------------------------------------------------------------------
# M13.3 Security Remediation regression tests
# ---------------------------------------------------------------------------


def test_export_evaluation_reports_rejects_symlinks_across_dir_parent_and_files(
    tmp_path, monkeypatch
):
    """H-1: Reject symlinked dir, parent ancestor, .json file, or .md file before writing."""
    report = AgentEvaluationReport(
        evaluation_id="eval-sym",
        run_id="run-sym",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-SYM-1",
        task_title="Check symlink safety",
        agent_result=AgentResult(status=AgentExecutionStatus.SUCCEEDED),
        verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
        overall_status=EvaluationStatus.REQUIRES_HUMAN_REVIEW,
    )

    sym_dir = tmp_path / "sym_dir"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_evaluation_reports(report, sym_dir)

    sym_parent = tmp_path / "sym_parent"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_parent)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_evaluation_reports(report, sym_parent / "nested" / "custom.json")

    file_dir = tmp_path / "file_dir"
    file_dir.mkdir()
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: self == file_dir / "evaluation_report.json",
    )
    with pytest.raises(ValueError, match="symlinked output file"):
        export_evaluation_reports(report, file_dir)

    custom_json = file_dir / "custom.json"
    custom_md = file_dir / "custom.md"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == custom_md)
    with pytest.raises(ValueError, match="symlinked output file"):
        export_evaluation_reports(report, custom_json)
    assert not custom_json.exists()


def test_temp_path_redaction_special_chars_unc_file_uri_prefixes_and_adversarial_perf():
    """M-1/M-2: Handle special chars, UNC, file://, codex/sandbox prefixes in linear time."""
    import time

    from repoforge.evaluation import _strip_temp_workspace_paths

    cases = [
        (
            r"Could not clean C:\Users\O'Connor\AppData\Local\Temp"
            r"\repoforge_agent_abc123\workspace: [WinError 5]",
            "Could not clean : [WinError 5]",
        ),
        (
            "/tmp/build (1)/My Folder [v2]/repoforge_agent_abc999/workspace/src/app.py",
            "src/app.py",
        ),
        (
            r"Error in C:\Users\dev\AppData\Local\Temp\repoforge-codex-xyz123\patch.diff",
            "Error in patch.diff",
        ),
        (
            "Error in /tmp/repoforge_sandbox_xyz123/workspace/tests/test_app.py",
            "Error in tests/test_app.py",
        ),
        (
            r"\\fileserver\share\Temp Dir\repoforge_agent_abc123\workspace\src\app.py",
            r"src\app.py",
        ),
        (
            "//fileserver/share/Temp Dir/repoforge_agent_abc123/workspace/src/app.py",
            "src/app.py",
        ),
        (
            "file:///C:/Users/My%20Name/AppData/Local/Temp/repoforge_agent_abc123/workspace/a.py",
            "a.py",
        ),
        (
            "file:///tmp/My Folder/repoforge_task_abc123/task.json",
            "task.json",
        ),
    ]
    for raw, expected in cases:
        assert _strip_temp_workspace_paths(raw) == expected

    # Relative paths and HTTP(S) URLs must remain intact.
    for untouched in (
        "Error in src/repoforge_agent_abc123/workspace/app.py",
        "Error in ./repoforge_agent_abc123/workspace/app.py",
        "http://example.com/tmp/repoforge_agent_abc123/workspace/app.py",
        "https://example.com/repoforge_agent_abc123/workspace/app.py",
    ):
        assert _strip_temp_workspace_paths(untouched) == untouched

    # Adversarial long/repeated inputs must scale linearly without quadratic backtracking.
    from repoforge.exporter import _TEMP_MARKER_RE

    assert not _TEMP_MARKER_RE.pattern.startswith("[/\\\\]+")
    assert _strip_temp_workspace_paths("/tmp/repoforge_agent_abc123/workspace_config.py") == (
        "workspace_config.py"
    )

    for build_input in (
        lambda n: "/" + "a/" * n,
        lambda n: " /a" * n,
        lambda n: r"C:\a " * n,
        lambda n: " /a" * n + "/repoforge_agent_1/workspace/x.py",
        lambda n: "/" * n + " repoforge",
        lambda n: "\\" * n + " repoforge",
    ):
        small_input = build_input(2000)
        large_input = build_input(50000)

        t0_small = time.perf_counter()
        small_out = _strip_temp_workspace_paths(small_input)
        dt_small = time.perf_counter() - t0_small

        t0_large = time.perf_counter()
        large_out = _strip_temp_workspace_paths(large_input)
        dt_large = time.perf_counter() - t0_large

        if "repoforge_agent_1" in large_input:
            assert small_out.endswith(" x.py")
            assert large_out.endswith(" x.py")
            assert "repoforge_agent_1" not in small_out
            assert "repoforge_agent_1" not in large_out
        else:
            assert large_out == large_input
            assert small_out == small_input

        # 25x input size must remain far below quadratic (625x) growth and under 0.5s.
        assert dt_large < 0.5
        assert dt_large <= max(dt_small * 60, 0.25)


def test_export_evaluation_sanitizes_markdown_fields_and_secrets_while_json_stays_verbatim(
    tmp_path,
):
    """
    M-2/M-3: Markdown fields redact temp paths/secrets and escape HTML/headings;
    JSON stays verbatim.
    """
    raw_title = "Fix <script>alert(1)</script>\n# Injected Title"
    raw_err = (
        r"Failed in C:\Users\dev\AppData\Local\Temp\repoforge-codex-123\app.py "
        "with OPENAI_API_KEY=sk-secret-999"
    )
    raw_detail = "Authorization: Basic dXNlcjpwYXNz in /tmp/repoforge_sandbox_1/workspace/a.py"
    verification = _make_verification_report(
        execution_status=StageStatus.FAILED,
        verification_status=VerificationStatus.FAILED,
        failure_details=[raw_detail + "\n# Injected Failure"],
        warnings=["Warning <img src=x> with GITHUB_TOKEN=ghp_secretToken123"],
    )
    report = AgentEvaluationReport(
        evaluation_id="eval-sanitize",
        run_id="run-sanitize",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id="RF-SEC-1",
        task_title=raw_title,
        agent_result=AgentResult(
            status=AgentExecutionStatus.FAILED,
            error_type="Error",
            error_message=raw_err,
            stderr="DB_PASSWORD=dbpass123\n",
        ),
        verification_status=VerificationStatus.FAILED,
        verification_report=verification,
        overall_status=EvaluationStatus.FAILED,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_FAILED,
        cleanup_warning="Cleanup warning\n# Injected Cleanup\n<script>bad()</script>",
    )

    files = export_evaluation_reports(report, tmp_path / "sanitized_out")
    json_data = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    md_text = Path(files["markdown"]).read_text(encoding="utf-8")

    # Structured JSON preserves raw strings verbatim.
    assert json_data["task_title"] == raw_title
    assert json_data["agent_result"]["error_message"] == raw_err
    assert (
        json_data["verification_report"]["failure_details"][0]
        == raw_detail + "\n# Injected Failure"
    )

    # Markdown redacts temp paths and secrets and neutralizes HTML/heading injections.
    assert "repoforge-codex-" not in md_text
    assert "repoforge_sandbox_" not in md_text
    assert "sk-secret-999" not in md_text
    assert "dXNlcjpwYXNz" not in md_text
    assert "ghp_secretToken123" not in md_text
    assert "dbpass123" not in md_text
    assert "<script>" not in md_text
    assert "<img src=x>" not in md_text
    assert "\n# Injected Title" not in md_text
    assert "\n# Injected Failure" not in md_text
    assert "\n# Injected Cleanup" not in md_text
    assert "&lt;script&gt;" in md_text
    assert "\\# Injected Cleanup" in md_text


def test_extract_changed_files_handles_c_quoted_unicode_spaces_and_blocks_unsafe():
    patch = (
        'diff --git "a/caf\\303\\251.txt" "b/caf\\303\\251.txt"\n'
        "--- /dev/null\n"
        '+++ "b/caf\\303\\251.txt"\n'
        "@@ -0,0 +1,2 @@\n"
        "+++ not_a_header.py\n"
        "+hello\n"
        "diff --git a/my dir/my file.txt b/my dir/my file.txt\n"
        "--- a/my dir/my file.txt\n"
        "+++ b/my dir/my file.txt\n"
        "@@ -1 +1 @@\n"
        "--- also_not_a_header.py\n"
        "+updated\n"
        "diff --git a/../escape.py b/../escape.py\n"
        "--- a/.GIT/config\n"
        "+++ b/C:drive.py\n"
        "rename from old name.py\n"
        "rename to new name.py\n"
    )
    assert _extract_changed_files(patch) == [
        "café.txt",
        "my dir/my file.txt",
        "old name.py",
        "new name.py",
    ]


def test_evaluate_task_preserves_evidence_and_resolves_target_symbol(tmp_path):
    """CSI-01: CodingTask preserves evidence.target_symbol through evaluate_task verification."""
    repo = _repository(tmp_path / "repo")

    task_with_evidence = CodingTask.model_validate(
        {
            **_task().model_dump(),
            "evidence": {
                "evidence_type": "ast_complexity",
                "source_path": "app.py",
                "target_symbol": "process",
                "confidence": 0.9,
            },
        }
    )
    assert task_with_evidence.evidence is not None
    assert task_with_evidence.evidence.target_symbol == "process"

    class _KeepSymbolAdapter(AgentAdapter):
        async def run(self, agent_input: AgentInput) -> AgentResult:
            assert agent_input.task.evidence is not None
            assert agent_input.task.evidence.target_symbol == "process"
            return AgentResult(
                status=AgentExecutionStatus.SUCCEEDED,
                patch=(
                    "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n"
                    " def process(payload):\n-    return payload\n+    return payload or {}\n"
                ),
            )

    passed_report = asyncio.run(
        evaluate_task(
            repo, task_with_evidence, adapter=_KeepSymbolAdapter(), execute_verification=False
        )
    )
    assert passed_report.verification_report is not None
    sym_res = passed_report.verification_report.task_results[0]
    assert sym_res.symbol_resolution_status is StageStatus.PASSED
    assert sym_res.resolved_symbols == ["process"]

    class _DeleteSymbolAdapter(AgentAdapter):
        async def run(self, agent_input: AgentInput) -> AgentResult:
            (agent_input.workspace_path / "app.py").write_text(
                "def renamed_process(payload):\n    return payload\n", encoding="utf-8"
            )
            return AgentResult(status=AgentExecutionStatus.SUCCEEDED, patch="")

    failed_report = asyncio.run(
        evaluate_task(
            repo, task_with_evidence, adapter=_DeleteSymbolAdapter(), execute_verification=False
        )
    )
    assert failed_report.verification_report is not None
    failed_sym = failed_report.verification_report.task_results[0]
    assert failed_sym.symbol_resolution_status is StageStatus.FAILED
    assert failed_sym.unresolved_symbols == ["process"]
    assert failed_report.overall_status is EvaluationStatus.FAILED

    # Legacy task without evidence remains compatible.
    legacy_task = CodingTask.model_validate(_task().model_dump())
    assert legacy_task.evidence is None
    legacy_report = asyncio.run(
        evaluate_task(repo, legacy_task, adapter=_DeleteSymbolAdapter(), execute_verification=False)
    )
    assert legacy_report.verification_report is not None
    assert (
        legacy_report.verification_report.task_results[0].symbol_resolution_status
        is StageStatus.SKIPPED
    )
