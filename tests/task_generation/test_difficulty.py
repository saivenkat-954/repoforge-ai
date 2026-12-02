import pytest

from repoforge.task_generation.difficulty import assess_difficulty


def test_classifies_simple_task_as_easy():
    task = {
        "title": "Fix a small formatting issue",
        "description": "Correct the formatting of a simple response.",
        "relevant_files": ["src/response.py"],
        "requirements": ["Fix the formatting"],
        "acceptance_criteria": [
            "Response uses correct formatting",
            "Existing behavior is preserved",
        ],
        "test_scenarios": ["Check formatted response", "Check existing behavior"],
    }

    result = assess_difficulty(task)

    assert result["difficulty"] == "easy"
    assert result["score"] == 0


def test_classifies_multi_file_task_as_medium():
    task = {
        "title": "Implement user profile updates",
        "description": "Allow users to update profile information across the application.",
        "relevant_files": [
            "src/routes/users.py",
            "src/services/users.py",
            "src/schemas/users.py",
        ],
        "requirements": [
            "Accept profile updates",
            "Validate input",
            "Return updated profile",
        ],
        "acceptance_criteria": [
            "Valid updates succeed",
            "Invalid updates are rejected",
        ],
        "test_scenarios": [
            "Valid input",
            "Invalid input",
        ],
    }

    result = assess_difficulty(task)

    assert result["difficulty"] == "medium"
    assert result["score"] == 4


def test_classifies_complex_task_as_hard():
    task = {
        "title": "Implement secure database migration and authentication",
        "description": (
            "Implement authentication, authorization, security, "
            "database migration and transaction handling."
        ),
        "relevant_files": [
            "src/auth.py",
            "src/database.py",
            "src/models.py",
            "src/routes.py",
            "src/services.py",
        ],
        "requirements": [
            "Authenticate users",
            "Authorize operations",
            "Migrate database",
            "Handle transactions",
            "Validate security",
        ],
        "acceptance_criteria": [
            "Authentication works",
            "Authorization is enforced",
            "Migration succeeds",
            "Transactions are handled",
            "Invalid requests are rejected",
            "Existing data is preserved",
        ],
        "test_scenarios": [
            "Valid login",
            "Invalid login",
            "Unauthorized access",
            "Migration success",
            "Transaction rollback",
            "Security validation",
        ],
    }

    result = assess_difficulty(task)

    assert result["difficulty"] == "hard"
    assert result["score"] >= 8


def test_rejects_invalid_task_field():
    task = {
        "relevant_files": "src/app.py",
    }

    with pytest.raises(ValueError):
        assess_difficulty(task)


def test_difficulty_assessment_is_deterministic():
    task = {
        "title": "Add a caching feature",
        "description": "Improve response performance using caching.",
        "relevant_files": ["src/cache.py", "src/service.py"],
        "requirements": ["Add caching"],
        "acceptance_criteria": ["Cache stores values", "Cache returns values"],
        "test_scenarios": ["Cache hit", "Cache miss"],
    }

    first_result = assess_difficulty(task)
    second_result = assess_difficulty(task)

    assert first_result == second_result


def _base_easy_task() -> dict:
    return {
        "title": "Fix a small formatting issue",
        "description": "Correct the formatting of a simple response.",
        "relevant_files": ["src/response.py"],
        "requirements": ["Fix the formatting"],
        "acceptance_criteria": [
            "Response uses correct formatting",
            "Existing behavior is preserved",
        ],
        "test_scenarios": ["Check formatted response", "Check existing behavior"],
    }


def test_structural_context_elevates_difficulty_deterministically():
    task = _base_easy_task()
    structural_context = {
        "line_count": 110,
        "parameter_count": 7,
        "nested_functions": ["inner_a", "inner_b"],
        "local_dependencies": ["dep_1", "dep_2", "dep_3", "dep_4"],
        "referenced_by_count": 5,
    }

    first = assess_difficulty(task, structural_context=structural_context)
    second = assess_difficulty(task, structural_context=structural_context)

    assert first == second
    assert first["score"] == 8
    assert first["difficulty"] == "hard"
    assert first["structural_signals"] == {
        "line_count": 110,
        "complexity": 0,
        "parameter_count": 7,
        "nested_functions_count": 2,
        "local_dependencies_count": 4,
        "referenced_by_count": 5,
    }


def test_task_structural_signals_elevate_difficulty_without_context():
    task = _base_easy_task()
    task["relevant_files"] = ["src/a.py", "src/b.py"]
    task["structural_signals"] = {
        "line_count": 55,
        "parameter_count": 7,
        "nested_functions_count": 2,
        "local_dependencies_count": 2,
        "referenced_by_count": 2,
    }

    result = assess_difficulty(task)

    # 2 (relevant_files) + 1 (line_count>=50) + 1 (params>=7)
    # + 1 (nested>=2) + 1 (local_deps>=2) + 1 (referenced_by>=2) = 7
    assert result["score"] == 7
    assert result["difficulty"] == "medium"


def test_category_label_lines_do_not_inflate_difficulty():
    task = _base_easy_task()
    task["description"] = (
        "Correct the formatting of a simple response.\n\n"
        "Category: security\n"
        "Category: performance\n"
    )

    result = assess_difficulty(task)

    assert result["matched_complexity_keywords"] == []
    assert result["score"] == 0
    assert result["difficulty"] == "easy"


@pytest.mark.parametrize(
    ("extra_fields", "structural_context", "expected_score", "expected_difficulty"),
    [
        (
            {"relevant_files": ["src/a.py", "src/b.py", "src/c.py"]},
            None,
            3,
            "easy",
        ),
        (
            {"relevant_files": ["src/a.py", "src/b.py", "src/c.py", "src/d.py"]},
            None,
            4,
            "medium",
        ),
        (
            {
                "relevant_files": ["src/a.py", "src/b.py", "src/c.py", "src/d.py"],
                "requirements": ["Req 1", "Req 2", "Req 3"],
            },
            {"line_count": 100},
            7,
            "medium",
        ),
        (
            {
                "relevant_files": ["src/a.py", "src/b.py", "src/c.py", "src/d.py"],
                "requirements": ["Req 1", "Req 2", "Req 3"],
            },
            {"line_count": 100, "parameter_count": 7},
            8,
            "hard",
        ),
    ],
)
def test_difficulty_score_boundaries_and_backward_compatibility(
    extra_fields,
    structural_context,
    expected_score,
    expected_difficulty,
):
    task = {**_base_easy_task(), **extra_fields}

    result = (
        assess_difficulty(task)
        if structural_context is None
        else assess_difficulty(task, structural_context=structural_context)
    )

    assert result["score"] == expected_score
    assert result["difficulty"] == expected_difficulty
