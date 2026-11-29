
from repoforge.task_generation.task_generator import generate_tasks


def test_generated_tasks_include_quality_scores(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    (source_dir / "example.py").write_text(
        "def example():\n    return True\n",
        encoding="utf-8",
    )

    context = {
        "repository": "scoring-test-repo",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {"path": "src/example.py"}
        ],
        "test_files": [],
    }

    result = generate_tasks(context, count=2)

    assert result["quality_report"]["total_tasks"] == result["generated_count"]
    assert 0 <= result["average_quality_score"] <= 100
    assert result["quality_grade"] in {
        "excellent",
        "good",
        "fair",
        "needs_improvement",
        "poor",
    }

    for task in result["tasks"]:
        assert "quality_score" in task
        assert "quality_grade" in task
        assert "quality_recommendations" in task


def test_quality_scores_are_available_without_validation_path():
    context = {
        "repository": "no-validation-repo",
        "candidate_files": [
            {"path": "src/example.py"}
        ],
        "test_files": [],
    }

    result = generate_tasks(context, count=2)

    assert result["validation_status"] == "skipped"
    assert result["quality_report"]["total_tasks"] == 2
    assert result["average_quality_score"] >= 0
    assert len(result["task_quality_scores"]) == 2


def test_quality_recommendations_have_task_ids():
    context = {
        "repository": "recommendation-test-repo",
        "candidate_files": [
            {"path": "src/example.py"}
        ],
        "test_files": [],
    }

    result = generate_tasks(context, count=2)

    for recommendation in result["recommendations"]:
        assert recommendation["task_id"]
        assert recommendation["recommendation"]
