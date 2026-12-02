import argparse
import json

import pytest

from repoforge import cli
from repoforge.agents import AgentExecutionStatus, AgentResult
from repoforge.evaluation import (
    AgentEvaluationReport,
    EvaluationStatus,
    TaskCorrectnessStatus,
)
from repoforge.verification import (
    BehavioralStatus,
    SandboxStatus,
    StageStatus,
    TestDiscoveryStatus,
    VerificationReport,
    VerificationStatus,
)


def test_cli_generates_reports(tmp_path, monkeypatch):
    repository = tmp_path / "repo"
    repository.mkdir()

    output = tmp_path / "reports"

    def fake_pipeline(repository_path, count):
        return {
            "project": "RepoForge AI",
            "repository": str(repository_path),
            "pipeline_status": "completed",
            "context_summary": {},
            "generation": {
                "generated_count": count,
                "verified_count": count,
                "rejected_count": 0,
                "quality_grade": "excellent",
                "average_quality_score": 95.0,
            },
        }

    monkeypatch.setattr(cli, "run_pipeline", fake_pipeline)

    exit_code = cli.main.__wrapped__() if hasattr(cli.main, "__wrapped__") else None

    # Test the command handler directly.
    import argparse

    args = argparse.Namespace(
        repo=str(repository),
        count=3,
        output=str(output),
    )

    monkeypatch.setattr(
        cli,
        "run_pipeline",
        fake_pipeline,
    )

    exit_code = cli.generate_command(args)

    assert exit_code == 0
    assert (output / "tasks.json").exists()
    assert (output / "report.md").exists()

    data = json.loads((output / "tasks.json").read_text(encoding="utf-8"))

    assert data["project"] == "RepoForge AI"


def test_cli_returns_error_for_invalid_repository(tmp_path, monkeypatch):
    import argparse

    args = argparse.Namespace(
        repo=str(tmp_path / "missing"),
        count=3,
        output=str(tmp_path / "reports"),
    )

    monkeypatch.setattr(
        cli,
        "run_pipeline",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("Invalid repository directory")),
    )

    assert cli.generate_command(args) == 1


def test_cli_outputs_quality_metrics_and_warnings(tmp_path, monkeypatch, capsys):
    import argparse

    repository = tmp_path / "repo"
    repository.mkdir()
    output = tmp_path / "reports"

    def fake_pipeline(repository_path, count):
        return {
            "project": "RepoForge AI",
            "repository": str(repository_path),
            "pipeline_status": "completed_with_warnings",
            "context_summary": {
                "languages": ["Python", "TypeScript"],
                "unsupported_analysis": [
                    {"path": "bad.ts", "language": "TypeScript", "reason": "Unbalanced braces"}
                ],
            },
            "generation": {
                "generated_count": 2,
                "verified_count": 1,
                "rejected_count": 1,
                "verification_success_rate": 50.0,
                "quality_grade": "good",
                "average_quality_score": 88.5,
                "diversity": {"score": 65.0},
                "category_distribution": {"security": 1},
                "rejected_tasks": [{"task_id": "RF-999", "errors": ["Near-duplicate task"]}],
            },
        }

    monkeypatch.setattr(cli, "run_pipeline", fake_pipeline)
    args = argparse.Namespace(repo=str(repository), count=2, output=str(output))

    exit_code = cli.generate_command(args)
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "Success rate:      50.0%" in captured.out
    assert "Verified avg score:88.5" in captured.out
    assert "Diversity score:   65.0" in captured.out
    assert "Categories:        security=1" in captured.out
    assert "RF-999: Near-duplicate task" in captured.out
    assert "bad.ts (TypeScript): Unbalanced braces" in captured.out


def _sample_task(task_id: str = "RF-CLI-001", title: str = "Validate input in app module") -> dict:
    return {
        "task_id": task_id,
        "title": title,
        "description": "Reject empty input payloads in `src/app.py` before processing.",
        "difficulty": "easy",
        "relevant_files": ["src/app.py"],
        "requirements": ["Raise ValueError on empty input in `src/app.py`."],
        "acceptance_criteria": [
            {"description": "Empty input raises ValueError."},
            {"description": "Valid input returns the processed value."},
        ],
        "test_scenarios": [
            "Pass empty input and assert ValueError.",
            "Pass valid input and assert expected return value.",
        ],
    }


def _fake_eval_report(
    task_id: str = "RF-CLI-001",
    overall_status: EvaluationStatus = EvaluationStatus.REQUIRES_HUMAN_REVIEW,
) -> AgentEvaluationReport:
    return AgentEvaluationReport(
        evaluation_id="evaluation-cli123",
        run_id="eval-cli123",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repository_identifier="repo",
        baseline_commit="abc123",
        task_id=task_id,
        task_title="Validate input in app module",
        changed_files=["src/app.py"],
        agent_result=AgentResult(
            status=(
                AgentExecutionStatus.SUCCEEDED
                if overall_status is not EvaluationStatus.FAILED
                else AgentExecutionStatus.FAILED
            ),
            error_message=None if overall_status is not EvaluationStatus.FAILED else "Agent failed",
            error_type=None if overall_status is not EvaluationStatus.FAILED else "ProcessError",
            duration_seconds=1.2,
        ),
        verification_status=VerificationStatus.REQUIRES_HUMAN_REVIEW,
        overall_status=overall_status,
        task_correctness_status=TaskCorrectnessStatus.NOT_VERIFIED_EXECUTION_SKIPPED,
    )


def test_cli_evaluate_single_task_and_json_output_path(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")
    out_json = tmp_path / "custom_eval.json"

    captured_calls: list[dict] = []

    async def fake_evaluate_task(**kwargs):
        captured_calls.append(kwargs)
        return _fake_eval_report(task_id=kwargs["task"].task_id)

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=str(task_file),
        task_id=None,
        output=str(out_json),
        timeout=120,
        verify_timeout=30,
        no_execute=True,
    )

    exit_code = cli.evaluate_command(args)
    out = capsys.readouterr().out

    assert exit_code == 0
    assert out_json.exists()
    assert out_json.with_suffix(".md").exists()
    assert len(captured_calls) == 1
    assert captured_calls[0]["adapter"].timeout_seconds == 120
    assert captured_calls[0]["verification_timeout_seconds"] == 30
    assert captured_calls[0]["execute_verification"] is False
    assert "Evaluation ID:     evaluation-cli123" in out
    assert "Changed files:     src/app.py" in out


def test_cli_evaluate_prefers_verified_tasks_and_supports_task_id(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    tasks_report = {
        "generation": {
            "tasks": [_sample_task("RF-ALL-1"), _sample_task("RF-ALL-2")],
            "verified_tasks": [_sample_task("RF-VER-1")],
        }
    }
    report_file = tmp_path / "tasks.json"
    report_file.write_text(json.dumps(tasks_report), encoding="utf-8")

    selected_ids: list[str] = []

    async def fake_evaluate_task(**kwargs):
        selected_ids.append(kwargs["task"].task_id)
        return _fake_eval_report(task_id=kwargs["task"].task_id)

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)

    # Without --task-id, verified_tasks is preferred
    args_default = argparse.Namespace(
        repo=str(repo),
        task_file=str(report_file),
        task_id=None,
        output=str(tmp_path / "out1"),
        timeout=900,
        verify_timeout=60,
        no_execute=False,
    )
    assert cli.evaluate_command(args_default) == 0
    assert (tmp_path / "out1" / "evaluation_report.json").exists()
    assert (tmp_path / "out1" / "evaluation_report.md").exists()

    # With --task-id, selects matching task from generation.tasks
    args_specific = argparse.Namespace(
        repo=str(repo),
        task_file=str(report_file),
        task_id="RF-ALL-2",
        output=str(tmp_path / "out2"),
        timeout=900,
        verify_timeout=60,
        no_execute=False,
    )
    assert cli.evaluate_command(args_specific) == 0
    assert selected_ids == ["RF-VER-1", "RF-ALL-2"]


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        (EvaluationStatus.PASSED, 0),
        (EvaluationStatus.REQUIRES_HUMAN_REVIEW, 0),
        (EvaluationStatus.FAILED, 1),
    ],
)
def test_cli_evaluate_exit_codes(tmp_path, monkeypatch, status, expected_code):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    async def fake_evaluate_task(**kwargs):
        return _fake_eval_report(overall_status=status)

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=str(task_file),
        task_id=None,
        output=str(tmp_path / "out"),
        timeout=900,
        verify_timeout=60,
        no_execute=True,
    )
    assert cli.evaluate_command(args) == expected_code


def test_cli_evaluate_errors_on_invalid_inputs(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task("RF-1")), encoding="utf-8")

    # Invalid repo
    assert (
        cli.evaluate_command(
            argparse.Namespace(
                repo=str(tmp_path / "missing_repo"),
                task_file=str(task_file),
                task_id=None,
                output=str(tmp_path / "out"),
                timeout=900,
                verify_timeout=60,
                no_execute=True,
            )
        )
        == 1
    )

    # Missing task file
    assert (
        cli.evaluate_command(
            argparse.Namespace(
                repo=str(repo),
                task_file=str(tmp_path / "missing.json"),
                task_id=None,
                output=str(tmp_path / "out"),
                timeout=900,
                verify_timeout=60,
                no_execute=True,
            )
        )
        == 1
    )

    # Unknown task ID
    assert (
        cli.evaluate_command(
            argparse.Namespace(
                repo=str(repo),
                task_file=str(task_file),
                task_id="RF-UNKNOWN",
                output=str(tmp_path / "out"),
                timeout=900,
                verify_timeout=60,
                no_execute=True,
            )
        )
        == 1
    )


def test_cli_evaluate_displays_cleanup_warning_only_when_present(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    current_warning: str | None = "Could not clean workspace: [WinError 5] Access is denied"

    async def fake_evaluate_task(**kwargs):
        return _fake_eval_report().model_copy(update={"cleanup_warning": current_warning})

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)

    out_with_warning = tmp_path / "out_warn"
    exit_code = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(out_with_warning),
            timeout=900,
            verify_timeout=60,
            no_execute=True,
        )
    )
    stdout_warn = capsys.readouterr().out
    assert exit_code == 0
    assert "Cleanup warning:   Could not clean workspace: [WinError 5] Access is denied" in (
        stdout_warn
    )

    current_warning = None
    out_without_warning = tmp_path / "out_clean"
    exit_code_clean = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(out_without_warning),
            timeout=900,
            verify_timeout=60,
            no_execute=True,
        )
    )
    stdout_clean = capsys.readouterr().out
    assert exit_code_clean == 0
    assert "Cleanup warning:" not in stdout_clean


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        (VerificationStatus.PASSED, 0),
        (VerificationStatus.REQUIRES_HUMAN_REVIEW, 0),
        (VerificationStatus.FAILED, 1),
        (VerificationStatus.ERROR, 1),
        (VerificationStatus.BLOCKED, 2),
        (VerificationStatus.SKIPPED, 2),
    ],
)
def test_cli_verify_exit_code_matrix(tmp_path, monkeypatch, status, expected_code):
    repo = tmp_path / "repo"
    repo.mkdir()

    def fake_verify_repository(**kwargs):
        return VerificationReport(
            verification_id="verify-cli-matrix",
            repository_identifier="repo",
            timestamp_utc="2026-01-01T00:00:00+00:00",
            verification_status=status,
            test_discovery_status=TestDiscoveryStatus.FOUND,
            sandbox_status=SandboxStatus.AVAILABLE,
            execution_status=StageStatus.PASSED,
            behavioral_verification_status=BehavioralStatus.BASELINE_TESTS_PASSED,
            requires_human_review=True,
        )

    monkeypatch.setattr(cli, "verify_repository", fake_verify_repository)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=None,
        output=str(tmp_path / f"out_{status.value}"),
        timeout=60,
        no_execute=True,
    )
    assert cli.verify_command(args) == expected_code


def test_cli_verify_no_execute_exit_code_with_and_without_task_file(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def process(x):\n    return x\n", encoding="utf-8")
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    # --task-file + --no-execute -> REQUIRES_HUMAN_REVIEW -> exit code 0
    with_task_code = cli.verify_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            output=str(tmp_path / "out_with_task"),
            timeout=60,
            no_execute=True,
        )
    )
    with_task_out = capsys.readouterr().out
    assert with_task_code == 0
    assert "Overall status:    requires_human_review" in with_task_out

    # --no-execute without --task-file -> SKIPPED -> exit code 2
    no_task_code = cli.verify_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=None,
            output=str(tmp_path / "out_no_task"),
            timeout=60,
            no_execute=True,
        )
    )
    no_task_out = capsys.readouterr().out
    assert no_task_code == 2
    assert "Overall status:    skipped" in no_task_out


def test_cli_evaluate_failed_status_consistency_across_stdout_json_and_markdown(
    tmp_path, monkeypatch, capsys
):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")
    out_dir = tmp_path / "eval_failed_out"

    failed_report = _fake_eval_report(overall_status=EvaluationStatus.FAILED).model_copy(
        update={
            "verification_status": VerificationStatus.SKIPPED,
            "task_correctness_status": TaskCorrectnessStatus.NOT_VERIFIED_AGENT_FAILED,
        }
    )

    async def fake_evaluate_task(**kwargs):
        return failed_report

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)
    exit_code = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(out_dir),
            timeout=900,
            verify_timeout=60,
            no_execute=True,
        )
    )
    stdout = capsys.readouterr().out
    assert exit_code == 1
    assert "Overall status:    failed" in stdout
    assert "Agent status:      failed" in stdout
    assert "Verification:      skipped" in stdout
    assert "Task correctness:  not_verified_agent_failed" in stdout

    json_data = json.loads((out_dir / "evaluation_report.json").read_text(encoding="utf-8"))
    md_text = (out_dir / "evaluation_report.md").read_text(encoding="utf-8")
    assert json_data["overall_status"] == "failed"
    assert json_data["agent_result"]["status"] == "failed"
    assert json_data["verification_status"] == "skipped"
    assert json_data["task_correctness_status"] == "not_verified_agent_failed"
    assert "- **Overall status:** `failed`" in md_text
    assert "- **Agent status:** `failed`" in md_text
    assert "- **Verification status:** `skipped`" in md_text
    assert "- **Task correctness status:** `not_verified_agent_failed`" in md_text


@pytest.mark.parametrize(("timeout", "verify_timeout"), [(0, 60), (900, 0)])
def test_cli_evaluate_rejects_non_positive_timeouts(tmp_path, capsys, timeout, verify_timeout):
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    exit_code = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(tmp_path / "out_invalid_timeout"),
            timeout=timeout,
            verify_timeout=verify_timeout,
            no_execute=True,
        )
    )
    stderr = capsys.readouterr().err
    assert exit_code == 1
    assert "timeout must be a positive integer" in stderr.lower()


# ---------------------------------------------------------------------------
# M13.3 Regression tests
# ---------------------------------------------------------------------------


def test_evaluate_command_handles_workspace_cleanup_error_cleanly(tmp_path, monkeypatch, capsys):
    """
    WorkspaceCleanupError raised by evaluate_task should produce a clean error,
    not 'Unexpected'.
    """
    from repoforge.agents.workspace import WorkspaceCleanupError

    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    async def raise_cleanup_error(**kwargs):
        raise WorkspaceCleanupError("Cannot delete sandbox directory: [WinError 5] Access denied")

    monkeypatch.setattr(cli, "evaluate_task", raise_cleanup_error)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=str(task_file),
        task_id=None,
        output=str(tmp_path / "out_cleanup"),
        timeout=900,
        verify_timeout=60,
        no_execute=True,
    )
    exit_code = cli.evaluate_command(args)
    stderr = capsys.readouterr().err

    assert exit_code == 1
    # Must say "evaluate error" not "Unexpected error"
    assert "RepoForge evaluate error" in stderr
    assert "Unexpected error" not in stderr


def test_evaluate_command_handles_workspace_error_cleanly(tmp_path, monkeypatch, capsys):
    """WorkspaceError raised by evaluate_task should produce a clean error message."""
    from repoforge.agents.workspace import WorkspaceError

    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    async def raise_workspace_error(**kwargs):
        raise WorkspaceError("Repository clone failed: not a git directory")

    monkeypatch.setattr(cli, "evaluate_task", raise_workspace_error)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=str(task_file),
        task_id=None,
        output=str(tmp_path / "out_workspace"),
        timeout=900,
        verify_timeout=60,
        no_execute=True,
    )
    exit_code = cli.evaluate_command(args)
    stderr = capsys.readouterr().err

    assert exit_code == 1
    assert "RepoForge evaluate error" in stderr
    assert "Unexpected error" not in stderr


def test_evaluate_command_redacts_temp_paths_in_cleanup_warning_output(
    tmp_path, monkeypatch, capsys
):
    """Cleanup warning printed to stdout must have temp workspace paths redacted."""
    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    raw_warning = (
        r"Could not clean C:\Users\dev\AppData\Local\Temp"
        r"\repoforge_agent_abc123\workspace: [WinError 5]"
    )

    async def fake_evaluate_task(**kwargs):
        return _fake_eval_report().model_copy(update={"cleanup_warning": raw_warning})

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)
    args = argparse.Namespace(
        repo=str(repo),
        task_file=str(task_file),
        task_id=None,
        output=str(tmp_path / "out_redact"),
        timeout=900,
        verify_timeout=60,
        no_execute=True,
    )
    exit_code = cli.evaluate_command(args)
    out = capsys.readouterr().out

    assert exit_code == 0
    assert "repoforge_agent_" not in out
    assert r"C:\Users\dev\AppData\Local\Temp" not in out
    assert "Cleanup warning:   Could not clean : [WinError 5]" in out


# ---------------------------------------------------------------------------
# M13.3 Security Remediation regression tests
# ---------------------------------------------------------------------------


def test_cli_evaluate_and_verify_redacts_secrets_and_temp_paths_in_stderr(
    tmp_path, monkeypatch, capsys
):
    """M-2/M-3: CLI exception stderr strips temp workspace paths and secrets."""
    from repoforge.agents.workspace import WorkspaceCleanupError

    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    async def raise_leaky_cleanup(**kwargs):
        raise WorkspaceCleanupError(
            r"Cannot clean C:\Users\dev\AppData\Local\Temp"
            r"\repoforge_agent_abc123\workspace with OPENAI_API_KEY=sk-cli-999"
        )

    monkeypatch.setattr(cli, "evaluate_task", raise_leaky_cleanup)
    eval_code = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(tmp_path / "out_eval_err"),
            timeout=900,
            verify_timeout=60,
            no_execute=True,
        )
    )
    eval_err = capsys.readouterr().err
    assert eval_code == 1
    assert "repoforge_agent_" not in eval_err
    assert r"C:\Users\dev\AppData\Local\Temp" not in eval_err
    assert "sk-cli-999" not in eval_err
    assert "[REDACTED]" in eval_err

    def raise_verify_err(**kwargs):
        raise ValueError(
            "Verify failed at /tmp/My Dir/repoforge_task_abc123/task.json "
            "Authorization: Basic dXNlcjpwYXNz"
        )

    monkeypatch.setattr(cli, "verify_repository", raise_verify_err)
    verify_code = cli.verify_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=None,
            output=str(tmp_path / "out_verify_err"),
            timeout=60,
            no_execute=True,
        )
    )
    verify_err = capsys.readouterr().err
    assert verify_code == 1
    assert "repoforge_task_" not in verify_err
    assert "/tmp/My Dir" not in verify_err
    assert "dXNlcjpwYXNz" not in verify_err
    assert "[REDACTED]" in verify_err


def test_cli_verify_and_evaluate_reject_symlinked_output_path(tmp_path, monkeypatch, capsys):
    """H-1: CLI commands must not dereference symlinked --output before exporter check."""
    from pathlib import Path

    repo = tmp_path / "repo"
    repo.mkdir()
    task_file = tmp_path / "task.json"
    task_file.write_text(json.dumps(_sample_task()), encoding="utf-8")

    sym_out = tmp_path / "sym_out"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_out)

    async def fake_evaluate_task(**kwargs):
        return _fake_eval_report()

    monkeypatch.setattr(cli, "evaluate_task", fake_evaluate_task)
    eval_code = cli.evaluate_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=str(task_file),
            task_id=None,
            output=str(sym_out),
            timeout=900,
            verify_timeout=60,
            no_execute=True,
        )
    )
    eval_err = capsys.readouterr().err
    assert eval_code == 1
    assert "symlinked output directory" in eval_err

    verify_code = cli.verify_command(
        argparse.Namespace(
            repo=str(repo),
            task_file=None,
            output=str(sym_out),
            timeout=60,
            no_execute=True,
        )
    )
    verify_err = capsys.readouterr().err
    assert verify_code == 1
    assert "symlinked output directory" in verify_err


def test_cli_generate_and_benchmark_reject_symlinked_outputs(tmp_path, monkeypatch, capsys):
    """M-NEW-1: generate and benchmark must not dereference symlinked --output paths."""
    from pathlib import Path

    repo = tmp_path / "repo"
    repo.mkdir()
    sym_out = tmp_path / "sym_out"
    sym_parent = tmp_path / "sym_parent"

    def fake_pipeline(repository_path, count):
        return {
            "project": "RepoForge AI",
            "repository": str(repository_path),
            "pipeline_status": "completed",
            "context_summary": {},
            "generation": {
                "generated_count": count,
                "verified_count": count,
                "rejected_count": 0,
                "quality_grade": "excellent",
                "average_quality_score": 95.0,
            },
        }

    monkeypatch.setattr(cli, "run_pipeline", fake_pipeline)
    monkeypatch.setattr(Path, "is_symlink", lambda self: self in {sym_out, sym_parent})

    gen_dir_code = cli.generate_command(
        argparse.Namespace(repo=str(repo), count=2, output=str(sym_out))
    )
    gen_dir_err = capsys.readouterr().err
    assert gen_dir_code == 1
    assert "symlinked output directory" in gen_dir_err

    gen_parent_code = cli.generate_command(
        argparse.Namespace(repo=str(repo), count=2, output=str(sym_parent / "nested"))
    )
    gen_parent_err = capsys.readouterr().err
    assert gen_parent_code == 1
    assert "symlinked output directory" in gen_parent_err

    gen_file_dir = tmp_path / "gen_file_dir"
    gen_file_dir.mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == gen_file_dir / "report.md")
    gen_file_code = cli.generate_command(
        argparse.Namespace(repo=str(repo), count=2, output=str(gen_file_dir))
    )
    gen_file_err = capsys.readouterr().err
    assert gen_file_code == 1
    assert "symlinked output file" in gen_file_err
    assert not (gen_file_dir / "tasks.json").exists()

    monkeypatch.setattr(Path, "is_symlink", lambda self: self in {sym_out, sym_parent})
    # Use a minimal dummy suite object so export_benchmark_reports runs and hits symlink guard.
    monkeypatch.setattr(cli, "run_benchmark_suite", lambda **kwargs: object())
    bench_dir_code = cli.benchmark_command(
        argparse.Namespace(
            suite="all",
            repo=None,
            fixtures_dir="benchmarks/fixtures",
            count=2,
            repetitions=1,
            output=str(sym_out),
            no_baseline=True,
        )
    )
    bench_dir_err = capsys.readouterr().err
    assert bench_dir_code == 1
    assert "symlinked output directory" in bench_dir_err


def test_cli_generate_category_feature_and_invalid_category(tmp_path):
    """CLI `generate --category feature` filters tasks and rejects invalid categories."""
    import subprocess
    import sys

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "alpha.py").write_text(
        "class AlphaBuilder:\n    def build(self):\n        return 1\n",
        encoding="utf-8",
    )
    (repo / "src" / "beta.py").write_text(
        "class BetaBuilder:\n    def build(self):\n        return 2\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    out_dir = tmp_path / "gen_out"
    ok_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "repoforge.cli",
            "generate",
            "--repo",
            str(repo),
            "--count",
            "2",
            "--category",
            "feature",
            "--output",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0
    report = json.loads((out_dir / "tasks.json").read_text(encoding="utf-8"))
    assert report["base_commit"] == head_sha
    assert len(report["generation"]["verified_tasks"]) == 2
    for task in report["generation"]["verified_tasks"]:
        assert task["category"] == "feature"
        assert task["base_commit"] == head_sha

    bad_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "repoforge.cli",
            "generate",
            "--repo",
            str(repo),
            "--category",
            "invalid_category",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_proc.returncode == 2
    assert "invalid choice" in bad_proc.stderr
