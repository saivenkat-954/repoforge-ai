"""Transparent 7-dimension task evaluation rubric."""

from __future__ import annotations

from typing import Any

from repoforge.benchmarking.result_schema import TaskEvaluationRecord
from repoforge.scorer import score_task


def evaluate_task_rubric(
    task: dict[str, Any],
    repository_context: dict[str, Any] | None,
    validation_passed: bool,
    originality_penalty: float = 0.0,
) -> TaskEvaluationRecord:
    """
    Evaluate a generated task using the 7-dimension RepoForge rubric.

    Distinguishes automated heuristic scoring and structural validation from
    human semantic correctness review.
    """
    scored = score_task(task, repository_context=repository_context)
    dims = scored.get("dimensions", {})

    rubric_dimensions = {
        "specificity": float(dims.get("instruction_clarity", {}).get("score", 0.0)),
        "repository_relevance": float(dims.get("repository_relevance", {}).get("score", 0.0)),
        "actionability": float(dims.get("task_completeness", {}).get("score", 0.0)),
        "acceptance_criteria": float(dims.get("acceptance_criteria", {}).get("score", 0.0)),
        "testability": float(dims.get("testability", {}).get("score", 0.0)),
        "originality": max(0.0, 100.0 - float(originality_penalty) * 4.0),
    }

    overall = max(0.0, round(float(scored.get("overall_score", 0.0)) - originality_penalty, 2))
    grade = str(scored.get("grade", "unrated"))

    return TaskEvaluationRecord(
        task_id=str(task.get("task_id", "unknown")),
        title=str(task.get("title", "Untitled")),
        category=str(task.get("category", "general")),
        validation_passed=validation_passed,
        automated_quality_score=overall,
        automated_grade=grade,
        dimensions=rubric_dimensions,
        semantic_originality_penalty=float(originality_penalty),
        correctness_status="requires_human_review",
        human_review_required=True,
    )
