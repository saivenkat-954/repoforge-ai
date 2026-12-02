import pytest

from repoforge import scorer
from repoforge.scorer import score_task, score_tasks
from repoforge.task_generation.diversity import DEFAULT_SIMILARITY_THRESHOLD


@pytest.fixture
def sample_task():
    return {
        "task_id": "TASK-001",
        "title": "Add input validation to the user registration endpoint",
        "description": (
            "Implement validation for user registration input. "
            "Reject invalid email addresses and passwords that do not "
            "meet the required security policy. Return clear error messages."
        ),
        "difficulty": "medium",
        "relevant_files": ["src/auth/register.py"],
        "requirements": [
            "Validate the email address before creating a user.",
            "Reject passwords shorter than the configured minimum length.",
            "Return appropriate validation errors for invalid input.",
        ],
        "acceptance_criteria": [
            {
                "description": (
                    "Invalid email addresses must return a validation error "
                    "without creating a user account."
                )
            },
            {"description": ("Valid registration input must create a user successfully.")},
        ],
        "test_scenarios": [
            "Submit a registration request with an invalid email address.",
            "Submit a registration request with a valid email and password.",
            "Submit a registration request with a password below the minimum length.",
        ],
    }


@pytest.fixture
def repository_context():
    return {
        "candidate_files": [
            {"path": "src/auth/register.py"},
            {"path": "src/auth/models.py"},
        ],
        "test_files": [
            {"path": "tests/test_register.py"},
        ],
    }


def test_score_task_returns_expected_structure(sample_task, repository_context):
    result = score_task(sample_task, repository_context)

    assert result["task_id"] == "TASK-001"
    assert 0 <= result["overall_score"] <= 100
    assert result["grade"] in {
        "excellent",
        "good",
        "fair",
        "needs_improvement",
        "poor",
    }
    assert "recommendations" in result


def test_all_scoring_dimensions_are_present(sample_task, repository_context):
    result = score_task(sample_task, repository_context)

    expected = {
        "instruction_clarity",
        "repository_relevance",
        "acceptance_criteria",
        "testability",
        "difficulty_calibration",
        "task_completeness",
    }

    assert set(result["dimensions"]) == expected


def test_scoring_weights_total_100(sample_task, repository_context):
    result = score_task(sample_task, repository_context)

    total_weight = sum(dimension["weight"] for dimension in result["dimensions"].values())

    assert total_weight == 100


def test_repository_relevance_uses_context(sample_task, repository_context):
    result = score_task(sample_task, repository_context)

    assert result["dimensions"]["repository_relevance"]["score"] == 100


def test_missing_repository_context_is_reported(sample_task):
    result = score_task(sample_task)

    assert result["dimensions"]["repository_relevance"]["score"] == 50
    assert result["recommendations"]


def test_batch_scoring(sample_task, repository_context):
    second_task = {
        **sample_task,
        "task_id": "TASK-002",
        "title": "Add password validation to user registration",
    }

    result = score_tasks(
        [sample_task, second_task],
        repository_context,
    )

    assert result["total_tasks"] == 2
    assert 0 <= result["average_score"] <= 100
    assert len(result["results"]) == 2
    assert "dimension_averages" in result


def test_empty_batch():
    result = score_tasks([])

    assert result["total_tasks"] == 0
    assert result["average_score"] == 0
    assert result["results"] == []


def test_invalid_task_type_raises_error():
    with pytest.raises(TypeError):
        score_task("not a valid task")


def test_vague_term_detection_uses_word_boundaries(sample_task, repository_context):
    sample_task["description"] = (
        "The request handler processes registration requests and validates incoming user data."
    )

    result = score_task(sample_task, repository_context)

    assert not any("handle" in recommendation for recommendation in result["recommendations"])


def test_non_observable_acceptance_criteria_reduce_score(sample_task, repository_context):
    sample_task["acceptance_criteria"][0] = {
        "description": (
            "The feature should be useful and reliable for users in normal operating conditions."
        )
    }

    result = score_task(sample_task, repository_context)

    criteria_score = result["dimensions"]["acceptance_criteria"]["score"]

    assert criteria_score < 100
    assert any(
        "observable" in recommendation.lower() for recommendation in result["recommendations"]
    )


def test_vague_boilerplate_task_receives_lower_score(sample_task, repository_context):
    specific_score = score_task(sample_task, repository_context)["overall_score"]

    vague_task = {
        **sample_task,
        "task_id": "TASK-VAGUE",
        "title": "Improve existing functionality",
        "description": (
            "Implement a meaningful extension to existing functionality "
            "and handle various things better without unintended behavior."
        ),
        "requirements": [
            "Make it better for representative input.",
            "Make it better for representative input.",
        ],
    }
    vague_result = score_task(vague_task, repository_context)
    assert vague_result["overall_score"] < specific_score
    assert any(
        "boilerplate" in rec.lower() or "duplicate" in rec.lower() or "vague" in rec.lower()
        for rec in vague_result["recommendations"]
    )


def test_batch_scoring_penalizes_near_duplicate_tasks(sample_task, repository_context):
    duplicate_task = {
        **sample_task,
        "task_id": "TASK-DUP",
    }
    report = score_tasks([sample_task, duplicate_task], repository_context)
    assert report["results"][1]["overall_score"] < report["results"][0]["overall_score"]
    assert report["results"][1].get("semantic_originality_penalty") == 15.0
    assert "category_distribution" in report


def test_scorer_shares_default_similarity_threshold_and_clamps_penalty():
    assert scorer.DEFAULT_SIMILARITY_THRESHOLD == DEFAULT_SIMILARITY_THRESHOLD == 0.80

    low_task = {
        "task_id": "TASK-LOW-1",
        "title": "Improve",
        "description": (
            "Make it better with good proper handle various etc some efficient "
            "meaningful extension existing functionality."
        ),
        "difficulty": "hard",
        "relevant_files": ["src/unrelated.py"],
        "requirements": [],
        "acceptance_criteria": [],
        "test_scenarios": [],
    }
    low_dup = {**low_task, "task_id": "TASK-LOW-2"}
    context = {"candidate_files": [{"path": "src/actual.py"}], "test_files": []}

    single_score = score_task(low_task, context)["overall_score"]
    assert single_score < 15.0

    report = score_tasks([low_task, low_dup], context)
    assert report["results"][1]["semantic_originality_penalty"] == 15.0
    assert report["results"][1]["overall_score"] == 0.0
    assert report["results"][1]["overall_score"] >= 0.0


def test_repository_relevance_basename_match_scores_80(sample_task):
    basename_context = {
        "candidate_files": [
            {"path": "other/nested/register.py"},
        ],
        "test_files": [],
    }
    result = score_task(sample_task, basename_context)
    assert result["dimensions"]["repository_relevance"]["score"] == 80


def test_difficulty_calibration_mismatch_scores_60_and_20(sample_task, repository_context):
    # sample_task estimates as "easy" (1 file, 3 reqs -> +1, 2 criteria, 3 scenarios -> score 1)
    one_step_mismatch = {**sample_task, "difficulty": "medium"}
    two_step_mismatch = {**sample_task, "difficulty": "hard"}

    res_one = score_task(one_step_mismatch, repository_context)
    res_two = score_task(two_step_mismatch, repository_context)

    assert res_one["dimensions"]["difficulty_calibration"]["score"] == 60
    assert res_two["dimensions"]["difficulty_calibration"]["score"] == 20
