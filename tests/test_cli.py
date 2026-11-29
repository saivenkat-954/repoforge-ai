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
from repoforge.verification import VerificationStatus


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
