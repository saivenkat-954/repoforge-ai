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
