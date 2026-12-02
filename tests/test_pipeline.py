import pytest

from repoforge import pipeline


def test_pipeline_runs_all_stages(tmp_path, monkeypatch):
    calls = []

    def fake_analyze(repository):
        calls.append("analysis")
        return {"languages": ["Python"]}

    def fake_build_context(repository_path, report):
        calls.append("context")
        return {
            "languages": ["Python"],
            "frameworks": ["FastAPI"],
            "candidate_files": [{"path": "src/app.py"}],
            "test_files": ["tests/test_app.py"],
            "available_capabilities": ["Python", "tests"],
        }

    def fake_generate_tasks(repository_context, count, existing_tasks):
        calls.append("generation")
        return {
            "validation_status": "completed",
            "generated_count": count,
            "verified_count": count,
            "rejected_count": 0,
        }

    monkeypatch.setattr(pipeline, "analyze_repository", fake_analyze)
    monkeypatch.setattr(pipeline, "build_context", fake_build_context)
    monkeypatch.setattr(pipeline, "generate_tasks", fake_generate_tasks)

    result = pipeline.run_pipeline(tmp_path, count=3)

    assert calls == ["analysis", "context", "generation"]
    assert result["project"] == "RepoForge AI"
    assert result["pipeline_status"] == "completed"
    assert result["context_summary"]["candidate_files"] == 1
    assert result["generation"]["generated_count"] == 3


def test_pipeline_reports_warnings(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "analyze_repository",
        lambda repository: {},
    )

    monkeypatch.setattr(
        pipeline,
        "build_context",
        lambda repository_path, report: {
            "languages": [],
            "frameworks": [],
            "candidate_files": [],
            "test_files": [],
            "available_capabilities": [],
        },
    )

    monkeypatch.setattr(
        pipeline,
        "generate_tasks",
        lambda repository_context, count, existing_tasks: {
            "validation_status": "failed",
        },
    )

    result = pipeline.run_pipeline(tmp_path)

    assert result["pipeline_status"] == "completed_with_warnings"


def test_pipeline_rejects_invalid_repository(tmp_path):
    invalid_path = tmp_path / "missing"

    with pytest.raises(ValueError, match="Invalid repository directory"):
        pipeline.run_pipeline(invalid_path)


@pytest.mark.parametrize("count", [0, 7, -1])
def test_pipeline_rejects_invalid_task_count(tmp_path, count):
    with pytest.raises(ValueError, match="between 1 and 6"):
        pipeline.run_pipeline(tmp_path, count=count)


def test_pipeline_rejects_boolean_task_count(tmp_path):
    with pytest.raises(ValueError, match="must be an integer"):
        pipeline.run_pipeline(tmp_path, count=True)


def test_pipeline_captures_base_commit_and_filters_feature_category(tmp_path):
    import re
    import subprocess

    repo = tmp_path / "git_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "src" / "service.py").write_text(
        "class PipelineService:\n"
        "    def run(self, items):\n"
        "        return [item.strip() for item in items]\n\n"
        "class ExportFormatter:\n"
        "    def format(self, payload):\n"
        "        return str(payload)\n",
        encoding="utf-8",
    )
    (repo / "src" / "loader.py").write_text(
        "class ConfigLoader:\n    def load(self, path):\n        return {}\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_service.py").write_text(
        "def test_run():\n    assert True\n",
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
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{40}", head_sha)

    result = pipeline.run_pipeline(repo, count=3, category="feature")
    assert result["base_commit"] == head_sha
    assert result["generation"]["verified_count"] == 3
    for task in result["generation"]["tasks"] + result["generation"]["verified_tasks"]:
        assert task["category"] == "feature"
        assert task["base_commit"] == head_sha


def test_pipeline_rejects_invalid_category(tmp_path):
    (tmp_path / "app.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported task category"):
        pipeline.run_pipeline(tmp_path, count=1, category="not_a_category")
