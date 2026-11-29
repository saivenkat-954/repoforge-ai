
import json

from repoforge import cli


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

    exit_code = cli.main.__wrapped__() if hasattr(
        cli.main, "__wrapped__"
    ) else None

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

    data = json.loads(
        (output / "tasks.json").read_text(encoding="utf-8")
    )

    assert data["project"] == "RepoForge AI"


def test_cli_returns_error_for_invalid_repository(
    tmp_path, monkeypatch
):
    import argparse

    args = argparse.Namespace(
        repo=str(tmp_path / "missing"),
        count=3,
        output=str(tmp_path / "reports"),
    )

    monkeypatch.setattr(
        cli,
        "run_pipeline",
        lambda **kwargs: (_ for _ in ()).throw(
            ValueError("Invalid repository directory")
        ),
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
                "rejected_tasks": [
                    {"task_id": "RF-999", "errors": ["Near-duplicate task"]}
                ],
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
