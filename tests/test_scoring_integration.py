import re

from repoforge.scorer import BOILERPLATE_PHRASES, VAGUE_TERMS, score_tasks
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


def test_evidence_generated_tasks_avoid_boilerplate_and_vague_penalties_in_score_tasks(tmp_path):
    src_dir = tmp_path / "src"
    tests_dir = tmp_path / "tests"
    src_dir.mkdir()
    tests_dir.mkdir()

    orders_src = (
        '@router.post("/orders")\n'
        "def create_order(payload, customer_id) -> dict:\n"
        '    """Persist an order record for the customer."""\n'
        "    # TODO: reject negative quantities\n"
        "    return {'customer_id': customer_id}\n"
    )
    (src_dir / "orders.py").write_text(orders_src, encoding="utf-8")

    processor_src = (
        "def reconcile_batch(request, a, b, c, d, e, f) -> list:\n"
        '    """Reconcile incoming batch items against stored entries."""\n'
        "    for group in request.groups:\n"
        "        for entry in group:\n"
        "            pass\n"
        "    return open(request.filename).read().splitlines()\n"
    )
    (src_dir / "processor.py").write_text(processor_src, encoding="utf-8")

    test_orders_src = (
        "def test_create_order():\n    assert create_order({}, 1) == {'customer_id': 1}\n"
    )
    (tests_dir / "test_orders.py").write_text(test_orders_src, encoding="utf-8")

    context = {
        "repository": "clean-scoring-repo",
        "repository_path": str(tmp_path),
        "languages": ["Python"],
        "frameworks": ["FastAPI", "Pytest"],
        "candidate_files": [
            {
                "path": "src/orders.py",
                "repository_path": str(tmp_path),
                "language": "Python",
                "functions": ["create_order"],
                "classes": [],
                "function_details": [
                    {
                        "name": "create_order",
                        "line": 2,
                        "end_line": 5,
                        "parameters": ["payload", "customer_id"],
                        "return_annotation": "dict",
                        "decorators": ['router.post("/orders")'],
                        "docstring": "Persist an order record for the customer.",
                    }
                ],
                "class_details": [],
                "api_endpoints": [
                    {
                        "method": "POST",
                        "path": "/orders",
                        "handler_symbol": "create_order",
                    }
                ],
                "source_excerpt": orders_src,
            },
            {
                "path": "src/processor.py",
                "repository_path": str(tmp_path),
                "language": "Python",
                "functions": ["reconcile_batch"],
                "classes": [],
                "function_details": [
                    {
                        "name": "reconcile_batch",
                        "line": 1,
                        "end_line": 6,
                        "parameters": ["request", "a", "b", "c", "d", "e", "f"],
                        "return_annotation": "list",
                        "decorators": [],
                        "docstring": "Reconcile incoming batch items against stored entries.",
                    }
                ],
                "class_details": [],
                "source_excerpt": processor_src,
            },
        ],
        "test_files": ["tests/test_orders.py"],
        "test_file_details": [
            {
                "path": "tests/test_orders.py",
                "functions": ["test_create_order"],
                "imports": [],
                "source_excerpt": test_orders_src,
            }
        ],
    }

    result = generate_tasks(context, count=4)
    assert result["generation_mode"] == "evidence_driven"
    assert result["generated_count"] == 4

    score_report = score_tasks(result["tasks"], repository_context=context)
    assert score_report["total_tasks"] == 4
    assert score_report["average_score"] >= 80.0

    for task, scored in zip(result["tasks"], score_report["results"], strict=True):
        recs = scored["recommendations"]
        assert not any(rec.startswith("Replace vague wording:") for rec in recs)
        assert "Replace generic boilerplate with repository-specific details." not in recs
        assert scored["dimensions"]["instruction_clarity"]["score"] == 100
        assert scored["overall_score"] >= 80.0

        combined = " ".join([task["title"], task["description"], *task["requirements"]]).lower()
        assert not any(phrase in combined for phrase in BOILERPLATE_PHRASES)
        assert not any(re.search(rf"\b{re.escape(term)}\b", combined) for term in VAGUE_TERMS)
