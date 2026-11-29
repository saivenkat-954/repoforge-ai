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
        "candidate_files": [{"path": "src/example.py"}],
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
        "candidate_files": [{"path": "src/example.py"}],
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
        "candidate_files": [{"path": "src/example.py"}],
        "test_files": [],
    }

    result = generate_tasks(context, count=2)

    for recommendation in result["recommendations"]:
        assert recommendation["task_id"]
        assert recommendation["recommendation"]


def test_verified_only_metrics_exclude_rejected_tasks(tmp_path, monkeypatch):
    from repoforge.task_generation import task_generator

    source_dir = tmp_path / "src"
    source_dir.mkdir()
    (source_dir / "app.py").write_text(
        "def handler(request):\n    # TODO: validate\n    return open(request.filename).read()\n",
        encoding="utf-8",
    )

    def fake_validate_tasks(tasks, repository_path):
        results = []
        for idx, task in enumerate(tasks):
            if idx == 0:
                results.append(
                    {
                        "task_id": task["task_id"],
                        "passed": True,
                        "status": "passed",
                        "errors": [],
                        "warnings": [],
                        "validated_task": task,
                    }
                )
            else:
                results.append(
                    {
                        "task_id": task["task_id"],
                        "passed": False,
                        "status": "failed",
                        "errors": ["Simulated rejection"],
                        "warnings": [],
                        "validated_task": None,
                    }
                )
        return {
            "total_tasks": len(tasks),
            "passed": 1,
            "failed": len(tasks) - 1,
            "success_rate": 50.0,
            "duplicate_pairs": [],
            "all_passed": False,
            "results": results,
        }

    monkeypatch.setattr(task_generator, "validate_tasks", fake_validate_tasks)

    context = {
        "repository": "verified-metrics-repo",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/app.py",
                "repository_path": str(tmp_path),
                "functions": ["handler"],
                "classes": [],
                "function_details": [
                    {
                        "name": "handler",
                        "line": 1,
                        "end_line": 3,
                        "parameters": ["request"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (source_dir / "app.py").read_text(encoding="utf-8"),
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=2)
    assert result["generated_count"] == 2
    assert result["verified_count"] == 1
    assert result["rejected_count"] == 1
    assert result["verification_success_rate"] == 50.0
    assert result["average_quality_score"] == result["verified_quality_report"]["average_score"]
    assert sum(result["grade_distribution"].values()) == 1
    assert sum(result["category_distribution"].values()) == 1
