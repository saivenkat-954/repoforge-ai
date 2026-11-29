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
    _extract_changed_files,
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
