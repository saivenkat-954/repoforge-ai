import re
from pathlib import Path
from typing import Any

from repoforge.agents.workspace import WorkspaceError, _run_git
from repoforge.analyzer import analyze_repository
from repoforge.task_generation.context_builder import build_context
from repoforge.task_generation.task_generator import generate_tasks

_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _resolve_base_commit(repository: Path) -> str | None:
    """Return the repository's 40-character HEAD commit SHA when available."""
    try:
        sha = _run_git(["rev-parse", "--verify", "HEAD"], cwd=repository)
    except WorkspaceError:
        return None
    normalized = sha.strip().lower()
    if _COMMIT_SHA_RE.fullmatch(normalized):
        return normalized
    return None


def run_pipeline(
    repository_path: str | Path,
    count: int = 5,
    existing_tasks: list[dict[str, Any]] | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """
    Execute the complete RepoForge AI task-generation pipeline.
    """

    repository = Path(repository_path).resolve()

    if not repository.exists() or not repository.is_dir():
        raise ValueError(f"Invalid repository directory: {repository}")

    if isinstance(count, bool) or not isinstance(count, int):
        raise ValueError("Task count must be an integer")

    if not 1 <= count <= 6:
        raise ValueError("Task count must be between 1 and 6")

    if existing_tasks is not None:
        if not isinstance(existing_tasks, list):
            raise ValueError("existing_tasks must be a list")

        if not all(isinstance(task, dict) for task in existing_tasks):
            raise ValueError("Every existing task must be a dictionary")

    base_commit = _resolve_base_commit(repository)

    # Stage 1: Repository intelligence
    intelligence_report = analyze_repository(repository)

    # Stage 2: Build repository-aware context
    repository_context = build_context(
        repository_path=repository,
        report=intelligence_report,
    )
    if base_commit is not None:
        repository_context["base_commit"] = base_commit

    # Stage 3: Generate, validate, and score tasks
    gen_kwargs: dict[str, Any] = {
        "repository_context": repository_context,
        "count": count,
        "existing_tasks": existing_tasks,
    }
    if category is not None:
        gen_kwargs["category"] = category
    generation_report = generate_tasks(**gen_kwargs)

    generated_count = generation_report.get("generated_count", 0)
    verified_count = generation_report.get("verified_count", 0)
    rejected_count = generation_report.get("rejected_count", 0)
    validation_status = generation_report.get("validation_status", "unknown")

    unsupported_analysis = repository_context.get("unsupported_analysis", [])

    if (
        validation_status != "completed"
        or rejected_count > 0
        or generated_count < count
        or bool(unsupported_analysis)
    ):
        pipeline_status = "completed_with_warnings"
    else:
        pipeline_status = "completed"

    return {
        "project": "RepoForge AI",
        "repository": str(repository),
        "base_commit": base_commit,
        "pipeline_status": pipeline_status,
        "intelligence": intelligence_report,
        "context_summary": {
            "languages": repository_context["languages"],
            "frameworks": repository_context["frameworks"],
            "candidate_files": len(repository_context["candidate_files"]),
            "test_files": len(repository_context["test_files"]),
            "capabilities": repository_context["available_capabilities"],
            "unsupported_analysis": unsupported_analysis,
        },
        "generation": generation_report,
        "execution_summary": {
            "requested_tasks": count,
            "generated_tasks": generated_count,
            "verified_tasks": verified_count,
            "rejected_tasks": rejected_count,
            "verification_success_rate": generation_report.get("verification_success_rate", 0.0),
            "validation_status": validation_status,
            "average_quality_score": generation_report.get("average_quality_score"),
            "all_generated_average_quality_score": generation_report.get(
                "all_generated_average_quality_score"
            ),
            "quality_grade": generation_report.get("quality_grade"),
            "grade_distribution": generation_report.get("grade_distribution", {}),
            "category_distribution": generation_report.get("category_distribution", {}),
            "diversity_score": generation_report.get("diversity", {}).get("score", 0.0),
            "unsupported_analysis_count": len(unsupported_analysis),
        },
    }
