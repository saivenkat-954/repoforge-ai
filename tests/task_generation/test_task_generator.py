import pytest

from repoforge.task_generation.schemas import CodingTask
from repoforge.task_generation.task_generator import generate_tasks


@pytest.fixture
def repository_context():
    return {
        "repository": "sample-project",
        "candidate_files": [
            {
                "path": "src/app.py",
                "functions": ["main"],
                "classes": [],
            }
        ],
        "test_files": ["tests/test_app.py"],
    }


def test_generates_valid_coding_tasks(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert len(result["tasks"]) == 3

    for task in result["tasks"]:
        validated = CodingTask.model_validate(task)
        assert validated.title
        assert validated.relevant_files


def test_generates_tasks_from_single_candidate_file(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["generated_count"] == 3
    assert all("src/app.py" in task["relevant_files"] for task in result["tasks"])


def test_includes_difficulty_and_diversity(repository_context):
    result = generate_tasks(repository_context, count=3)

    assert result["diversity"]["total_tasks"] == 3

    for task in result["tasks"]:
        assert task["difficulty"] in {"easy", "medium", "hard"}
        assert "difficulty_assessment" in task
        assert "category" in task


def test_rejects_empty_candidate_files(repository_context):
    repository_context["candidate_files"] = []

    with pytest.raises(ValueError):
        generate_tasks(repository_context)


def test_rejects_invalid_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=0)

    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=7)


def test_rejects_boolean_task_count(repository_context):
    with pytest.raises(ValueError):
        generate_tasks(repository_context, count=True)


def test_skips_duplicate_tasks(repository_context):
    existing_tasks = [
        {
            "task_id": "existing-1",
            "title": "Extend functionality in app.py",
            "description": (
                "Implement a meaningful extension to the existing "
                "functionality in src/app.py. Preserve existing behavior "
                "while adding clearly defined and testable capabilities."
            ),
        }
    ]

    result = generate_tasks(
        repository_context,
        count=1,
        existing_tasks=existing_tasks,
    )

    assert result["skipped_duplicates"] == 1
    assert result["generated_count"] == 1

    # The generator should continue and find a unique alternative.
    assert result["tasks"][0]["title"] != existing_tasks[0]["title"]


def test_generator_skips_near_duplicate_before_validation(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "alpha.py").write_text(
        "def alpha_worker(a, b, c, d, e, f, g):\n    return a + b\n",
        encoding="utf-8",
    )
    (src_dir / "beta.py").write_text(
        "def beta_worker(a, b, c, d, e, f, g):\n    return a * b\n",
        encoding="utf-8",
    )

    context = {
        "repository": "multi-refactor",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/alpha.py",
                "repository_path": str(tmp_path),
                "functions": ["alpha_worker"],
                "classes": [],
                "function_details": [
                    {
                        "name": "alpha_worker",
                        "line": 1,
                        "end_line": 2,
                        "parameters": ["a", "b", "c", "d", "e", "f", "g"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": "def alpha_worker(a, b, c, d, e, f, g):\n    return a + b\n",
            },
            {
                "path": "src/beta.py",
                "repository_path": str(tmp_path),
                "functions": ["beta_worker"],
                "classes": [],
                "function_details": [
                    {
                        "name": "beta_worker",
                        "line": 1,
                        "end_line": 2,
                        "parameters": ["a", "b", "c", "d", "e", "f", "g"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": "def beta_worker(a, b, c, d, e, f, g):\n    return a * b\n",
            },
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=2)
    assert result["skipped_duplicates"] >= 1
    assert result["rejected_count"] == 0


def test_generated_tasks_with_distinct_symbols_pass_validation(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "billing.py").write_text(
        "def calculate_invoice_totals(\n"
        "    subtotal, tax_rate, discount, currency, region, customer_tier, rounding_mode\n"
        "):\n"
        '    """Compute final invoice totals across regional tax rules and tier discounts."""\n'
        "    return subtotal\n",
        encoding="utf-8",
    )
    (src_dir / "ingestion.py").write_text(
        "def parse_external_payload(request):\n"
        '    """Read uploaded user payload from request."""\n'
        "    return open(request.filename).read()\n",
        encoding="utf-8",
    )

    context = {
        "repository": "distinct-tasks",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/billing.py",
                "repository_path": str(tmp_path),
                "functions": ["calculate_invoice_totals"],
                "classes": [],
                "function_details": [
                    {
                        "name": "calculate_invoice_totals",
                        "line": 1,
                        "end_line": 3,
                        "parameters": [
                            "subtotal",
                            "tax_rate",
                            "discount",
                            "currency",
                            "region",
                            "customer_tier",
                            "rounding_mode",
                        ],
                        "docstring": (
                            "Compute final invoice totals across regional tax rules "
                            "and tier discounts."
                        ),
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "billing.py").read_text(encoding="utf-8"),
            },
            {
                "path": "src/ingestion.py",
                "repository_path": str(tmp_path),
                "functions": ["parse_external_payload"],
                "classes": [],
                "function_details": [
                    {
                        "name": "parse_external_payload",
                        "line": 1,
                        "end_line": 3,
                        "parameters": ["request"],
                        "docstring": "Read uploaded user payload from request.",
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "ingestion.py").read_text(encoding="utf-8"),
            },
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=2)
    assert result["generated_count"] == 2
    assert result["verified_count"] == 2
    assert result["rejected_count"] == 0


def test_category_balancing_and_no_fabricated_categories(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "service.py").write_text(
        "def process_items(request, a, b, c, d, e, f):\n"
        "    # TODO: handle edge case\n"
        "    for x in request.items:\n"
        "        for y in x:\n"
        "            pass\n"
        "    return open(request.filename).read()\n",
        encoding="utf-8",
    )

    context = {
        "repository": "balanced-repo",
        "repository_path": str(tmp_path),
        "candidate_files": [
            {
                "path": "src/service.py",
                "repository_path": str(tmp_path),
                "functions": ["process_items"],
                "classes": [],
                "function_details": [
                    {
                        "name": "process_items",
                        "line": 1,
                        "end_line": 6,
                        "parameters": ["request", "a", "b", "c", "d", "e", "f"],
                        "decorators": [],
                    }
                ],
                "class_details": [],
                "source_excerpt": (src_dir / "service.py").read_text(encoding="utf-8"),
            }
        ],
        "test_files": [],
        "test_file_details": [],
    }

    result = generate_tasks(context, count=4)
    categories = [task["category"] for task in result["tasks"]]
    # Evidence exists for bug_fix, refactoring, security, performance — never api/feature.
    assert len(set(categories)) == 4
    assert set(categories) == {"bug_fix", "refactoring", "security", "performance"}
