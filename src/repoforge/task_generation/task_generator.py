
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from repoforge.scorer import score_tasks
from repoforge.validator import validate_tasks

from repoforge.task_generation.schemas import (
    AcceptanceCriterion,
    CodingTask,
    Difficulty,
)
from repoforge.task_generation.difficulty import assess_difficulty
from repoforge.task_generation.diversity import (
    calculate_diversity_score,
    categorize_task,
    find_similar_tasks,
)


TASK_TEMPLATES = [
    {
        "category": "feature",
        "title": "Extend functionality in {file}",
        "description": (
            "Implement a meaningful extension to the existing "
            "functionality in {file}. Preserve existing behavior "
            "while adding clearly defined and testable capabilities."
        ),
        "requirements": [
            "Inspect the existing implementation before making changes.",
            "Implement the extension without breaking existing behavior.",
            "Keep the implementation consistent with the repository architecture.",
        ],
        "criteria": [
            "The new functionality works correctly with valid inputs.",
            "Existing functionality continues to work as expected.",
        ],
        "scenarios": [
            "Verify the new functionality using valid input.",
            "Verify that existing behavior remains unchanged.",
        ],
    },
    {
        "category": "bug_fix",
        "title": "Fix error handling in {file}",
        "description": (
            "Review the error-handling behavior in {file} and improve "
            "how unexpected or invalid inputs are handled. Ensure "
            "failures are predictable and do not cause unintended behavior."
        ),
        "requirements": [
            "Identify potential failure cases in the existing implementation.",
            "Handle invalid inputs and expected exceptions safely.",
            "Preserve the existing public interface.",
        ],
        "criteria": [
            "Invalid inputs produce predictable error behavior.",
            "Valid inputs continue to work without regressions.",
        ],
        "scenarios": [
            "Test the implementation with invalid input.",
            "Test normal execution after the error-handling changes.",
        ],
    },
    {
        "category": "refactoring",
        "title": "Refactor implementation in {file}",
        "description": (
            "Improve the internal structure of {file} to make the "
            "implementation easier to understand and maintain, "
            "without changing its externally observable behavior."
        ),
        "requirements": [
            "Identify duplicated or unnecessarily complex logic.",
            "Improve readability and organization.",
            "Maintain existing function and class behavior.",
        ],
        "criteria": [
            "The refactored implementation preserves existing behavior.",
            "The updated code is easier to maintain and understand.",
        ],
        "scenarios": [
            "Run existing tests against the refactored implementation.",
            "Verify important functions retain their expected behavior.",
        ],
    },
    {
        "category": "api",
        "title": "Improve API behavior using {file}",
        "description": (
            "Review the API-related implementation in {file} and "
            "improve its handling of requests and responses. Keep "
            "the behavior consistent with existing application conventions."
        ),
        "requirements": [
            "Inspect existing request and response handling.",
            "Ensure invalid requests are handled consistently.",
            "Preserve compatibility with existing API behavior.",
        ],
        "criteria": [
            "Valid requests receive the expected responses.",
            "Invalid requests produce appropriate error responses.",
        ],
        "scenarios": [
            "Test a valid request.",
            "Test an invalid request and verify its error response.",
        ],
    },
    {
        "category": "security",
        "title": "Strengthen input safety in {file}",
        "description": (
            "Review {file} for input-handling risks and strengthen "
            "its validation and defensive checks. Ensure untrusted "
            "input cannot trigger unintended application behavior."
        ),
        "requirements": [
            "Identify inputs that require validation.",
            "Reject or safely handle malformed input.",
            "Avoid exposing sensitive implementation details in errors.",
        ],
        "criteria": [
            "Malformed input is safely rejected or handled.",
            "Valid application behavior is preserved.",
        ],
        "scenarios": [
            "Test malformed or unexpected input.",
            "Test normal behavior with valid input.",
        ],
    },
    {
        "category": "performance",
        "title": "Optimize processing in {file}",
        "description": (
            "Review the implementation in {file} and identify "
            "opportunities to reduce unnecessary processing or "
            "resource usage without changing expected results."
        ),
        "requirements": [
            "Identify an avoidable performance bottleneck.",
            "Improve the implementation without changing its output.",
            "Avoid introducing unnecessary dependencies.",
        ],
        "criteria": [
            "The optimized implementation produces the expected results.",
            "The changes do not introduce functional regressions.",
        ],
        "scenarios": [
            "Test normal processing with representative input.",
            "Compare behavior before and after the optimization.",
        ],
    },
]


def _normalize_task(task: Mapping[str, Any] | CodingTask) -> dict:
    """Convert an existing task into a JSON-compatible dictionary."""
    if isinstance(task, CodingTask):
        return task.model_dump(mode="json")

    return dict(task)


def generate_tasks(
    repository_context: Mapping[str, Any],
    count: int = 5,
    existing_tasks: Sequence[Mapping[str, Any] | CodingTask] | None = None,
) -> dict[str, Any]:
    """
    Generate structured coding tasks from repository context.

    Returns generated tasks with difficulty, category, duplicate
    detection, diversity, independent validation, and quality scores.
    """

    # Validate requested task count.
    if not isinstance(count, int) or isinstance(count, bool):
        raise ValueError("count must be an integer")

    if not 1 <= count <= len(TASK_TEMPLATES):
        raise ValueError(
            f"count must be between 1 and {len(TASK_TEMPLATES)}"
        )

    # Read repository context.
    candidate_files = repository_context.get("candidate_files", [])

    if not candidate_files:
        raise ValueError(
            "Repository context must contain candidate source files"
        )

    existing = [
        _normalize_task(task)
        for task in (existing_tasks or [])
    ]

    generated = []
    skipped_duplicates = 0
    test_files = repository_context.get("test_files", [])

    # Generate tasks using the available templates.
    for template_index, template in enumerate(TASK_TEMPLATES):

        if len(generated) >= count:
            break

        candidate = candidate_files[
            template_index % len(candidate_files)
        ]

        file_path = candidate.get("path")

        if not file_path:
            continue

        title = template["title"].format(
            file=file_path.rsplit("/", 1)[-1]
        )

        description = template["description"].format(
            file=file_path
        )

        relevant_files = [file_path]

        if test_files:
            relevant_files.append(test_files[0])

        task_data = {
            "task_id": f"RF-{uuid4().hex[:8]}",
            "title": title,
            "description": description,
            "difficulty": Difficulty.EASY.value,
            "relevant_files": list(dict.fromkeys(relevant_files)),
            "requirements": template["requirements"],
            "acceptance_criteria": [
                {"description": item}
                for item in template["criteria"]
            ],
            "test_scenarios": template["scenarios"],
        }

        # Assess task difficulty.
        difficulty_result = assess_difficulty(task_data)
        task_data["difficulty"] = difficulty_result["difficulty"]

        # Validate task schema.
        validated_task = CodingTask.model_validate(task_data)
        task_dict = validated_task.model_dump(mode="json")

        # Check for duplicate or highly similar tasks.
        comparison_pool = existing + generated

        duplicates = find_similar_tasks(
            task_dict,
            comparison_pool,
        )

        if duplicates:
            skipped_duplicates += 1
            continue

        generated.append({
            **task_dict,
            "category": categorize_task(task_dict),
            "difficulty_assessment": difficulty_result,
        })

    # Calculate diversity after task generation.
    diversity = calculate_diversity_score(generated)

    # --------------------------------------------------
    # INDEPENDENT TASK VALIDATION
    # --------------------------------------------------

    repository_path = repository_context.get("repository_path")

    if repository_path:
        validation = validate_tasks(
            tasks=generated,
            repository_path=repository_path,
        )

        validation_status = "completed"

        verified_tasks = [
            result["validated_task"]
            for result in validation["results"]
            if result["passed"]
        ]

        rejected_tasks = [
            {
                "task_id": result["task_id"],
                "errors": result["errors"],
                "warnings": result["warnings"],
            }
            for result in validation["results"]
            if not result["passed"]
        ]

    else:
        validation = {
            "total_tasks": 0,
            "passed": 0,
            "failed": 0,
            "success_rate": 0.0,
            "duplicate_pairs": [],
            "all_passed": False,
            "results": [],
            "message": (
                "Independent validation was skipped because "
                "repository_path was not provided."
            ),
        }

        validation_status = "skipped"
        verified_tasks = []
        rejected_tasks = []

    # --------------------------------------------------
    # TASK QUALITY SCORING
    # --------------------------------------------------

    # Score every generated task independently of validation.
    quality_report = score_tasks(
        tasks=generated,
        repository_context=dict(repository_context),
    )

    quality_by_id = {
        result["task_id"]: result
        for result in quality_report["results"]
    }

    # Attach quality information to generated tasks.
    for task in generated:
        quality = quality_by_id.get(task["task_id"])

        if quality:
            task["quality_score"] = quality["overall_score"]
            task["quality_grade"] = quality["grade"]
            task["quality_recommendations"] = quality["recommendations"]

    # Keep quality information consistent in verified task records.
    for task in verified_tasks:
        quality = quality_by_id.get(task.get("task_id"))

        if quality:
            task["quality_score"] = quality["overall_score"]
            task["quality_grade"] = quality["grade"]
            task["quality_recommendations"] = quality["recommendations"]

    # Collect recommendations across all generated tasks.
    recommendations = [
        {
            "task_id": result["task_id"],
            "recommendation": recommendation,
        }
        for result in quality_report["results"]
        for recommendation in result["recommendations"]
    ]

    # --------------------------------------------------
    # FINAL GENERATION REPORT
    # --------------------------------------------------

    return {
        "repository": repository_context.get(
            "repository", "unknown"
        ),
        "requested_count": count,
        "generated_count": len(generated),
        "skipped_duplicates": skipped_duplicates,
        "tasks": generated,
        "diversity": diversity,

        # Validation information.
        "validation_status": validation_status,
        "validation": validation,
        "verified_count": len(verified_tasks),
        "verified_tasks": verified_tasks,
        "rejected_count": len(rejected_tasks),
        "rejected_tasks": rejected_tasks,

        # Quality scoring information.
        "quality_report": quality_report,
        "average_quality_score": quality_report["average_score"],
        "quality_grade": quality_report["grade"],
        "task_quality_scores": quality_report["results"],
        "recommendations": recommendations,
    }
