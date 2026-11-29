"""Reproducible benchmark runner for RepoForge AI."""

from __future__ import annotations

import platform
import statistics
import subprocess
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from uuid import uuid4

from repoforge.analyzer import analyze_repository
from repoforge.benchmarking.evaluation import evaluate_task_rubric
from repoforge.benchmarking.repository_suite import discover_benchmark_suite
from repoforge.benchmarking.result_schema import (
    AggregateBenchmarkMetrics,
    BaselineComparison,
    BenchmarkSuiteResult,
    RepositoryBenchmarkResult,
    TaskEvaluationRecord,
    TimingStats,
)
from repoforge.task_generation.context_builder import build_context
from repoforge.task_generation.task_generator import generate_tasks
from repoforge.validator import validate_tasks


def _get_repoforge_version() -> str:
    try:
        return version("repoforge-ai")
    except PackageNotFoundError:
        return "0.1.0"


def _get_git_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=3,
        )
        return proc.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _run_baseline_comparison(
    repository_context: dict[str, Any],
    count: int,
) -> BaselineComparison:
    """Run a file-only baseline without AST/structural intelligence or evidence detection."""
    stripped_candidates = [
        {"path": item["path"]}
        for item in repository_context.get("candidate_files", [])
        if isinstance(item, dict) and item.get("path")
    ]
    if not stripped_candidates:
        return BaselineComparison()

    baseline_context = {
        "repository": repository_context.get("repository", "unknown"),
        "repository_path": repository_context.get("repository_path"),
        "candidate_files": stripped_candidates,
        "test_files": repository_context.get("test_files", []),
        "test_file_details": [],
    }
    report = generate_tasks(repository_context=baseline_context, count=count)
    verified_count = int(report.get("verified_count", 0))
    return BaselineComparison(
        generated_count=int(report.get("generated_count", 0)),
        verified_count=verified_count,
        rejected_count=int(report.get("rejected_count", 0)),
        verification_success_rate=float(report.get("verification_success_rate", 0.0)),
        verified_average_quality_score=(
            float(report["average_quality_score"]) if verified_count > 0 else None
        ),
        semantic_diversity_score=float(report.get("diversity", {}).get("score", 0.0)),
        evidence_grounded_tasks=0,
    )


def run_repository_benchmark(
    repository_path: str | Path,
    count: int = 5,
    repetitions: int = 1,
    fixture_id: str | None = None,
    include_baseline: bool = True,
) -> RepositoryBenchmarkResult:
    """Execute the RepoForge pipeline on one repository and capture benchmark metrics."""
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) or repetitions < 1:
        raise ValueError("repetitions must be a positive integer")

    root = Path(repository_path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository directory: {root}")

    durations: list[float] = []
    last_intelligence: dict[str, Any] = {}
    last_context: dict[str, Any] = {}
    last_generation: dict[str, Any] = {}
    analysis_duration = 0.0
    generation_duration = 0.0
    validation_duration: float | None = None

    for _ in range(repetitions):
        t0 = time.perf_counter()
        intelligence = analyze_repository(root)
        context = build_context(repository_path=root, report=intelligence)
        t1 = time.perf_counter()

        generation = generate_tasks(repository_context=context, count=count)
        t2 = time.perf_counter()

        tasks_list = generation.get("tasks", [])
        if tasks_list:
            vt0 = time.perf_counter()
            validate_tasks(tasks=tasks_list, repository_path=root)
            vt1 = time.perf_counter()
            validation_duration = round(vt1 - vt0, 6)
        else:
            validation_duration = None

        analysis_duration = round(t1 - t0, 6)
        generation_duration = round(t2 - t1, 6)
        total = round(t2 - t0, 6)
        durations.append(total)

        last_intelligence = intelligence
        last_context = context
        last_generation = generation

    total_duration = round(statistics.median(durations), 6)
    timing_stats = TimingStats(
        repetitions=repetitions,
        min_seconds=round(min(durations), 6),
        median_seconds=total_duration,
        max_seconds=round(max(durations), 6),
    )

    generated_count = int(last_generation.get("generated_count", 0))
    verified_count = int(last_generation.get("verified_count", 0))
    rejected_count = int(last_generation.get("rejected_count", 0))
    unsupported = list(last_context.get("unsupported_analysis", []))
    validation_status = str(last_generation.get("validation_status", "unknown"))

    if (
        validation_status != "completed"
        or rejected_count > 0
        or generated_count < count
        or unsupported
    ):
        pipeline_status = "completed_with_warnings"
    else:
        pipeline_status = "completed"

    summary = last_intelligence.get("summary", {})
    files_scanned = int(summary.get("total_files", 0))
    source_files_detected = int(
        summary.get("analyzed_files", len(last_context.get("candidate_files", [])))
    )
    test_files_detected = len(last_context.get("test_files", []))

    verified_avg: float | None = (
        float(last_generation["average_quality_score"])
        if verified_count > 0 and last_generation.get("average_quality_score") is not None
        else None
    )
    all_gen_avg: float | None = (
        float(last_generation["all_generated_average_quality_score"])
        if generated_count > 0
        and last_generation.get("all_generated_average_quality_score") is not None
        else None
    )

    tasks_per_sec = (
        round(generated_count / total_duration, 2)
        if total_duration > 0 and generated_count > 0
        else None
    )

    quality_by_id = {
        item["task_id"]: item
        for item in last_generation.get("quality_report", {}).get("results", [])
    }
    verified_ids = {t.get("task_id") for t in last_generation.get("verified_tasks", [])}
    rejected_by_id = {
        item.get("task_id"): item for item in last_generation.get("rejected_tasks", [])
    }

    evaluations: list[TaskEvaluationRecord] = []
    sample_tasks: list[dict[str, Any]] = []
    for task in last_generation.get("tasks", []):
        tid = task.get("task_id")
        q_item = quality_by_id.get(tid, {})
        penalty = float(q_item.get("semantic_originality_penalty", 0.0))
        is_verified = tid in verified_ids
        evaluations.append(
            evaluate_task_rubric(
                task=task,
                repository_context=last_context,
                validation_passed=is_verified,
                originality_penalty=penalty,
            )
        )
        sample_tasks.append(
            {
                **task,
                "validation_passed": is_verified,
                "rejection_details": rejected_by_id.get(tid),
            }
        )

    baseline = _run_baseline_comparison(last_context, count=count) if include_baseline else None

    return RepositoryBenchmarkResult(
        fixture_id=fixture_id or root.name,
        repository_name=str(last_intelligence.get("repository", root.name)),
        repository_path=str(root),
        pipeline_status=pipeline_status,
        files_scanned=files_scanned,
        source_files_detected=source_files_detected,
        test_files_detected=test_files_detected,
        languages_detected=list(last_context.get("languages", [])),
        frameworks_detected=list(last_context.get("frameworks", [])),
        unsupported_analysis_warnings=unsupported,
        requested_task_count=count,
        generated_task_count=generated_count,
        verified_task_count=verified_count,
        rejected_task_count=rejected_count,
        verification_success_rate=float(last_generation.get("verification_success_rate", 0.0)),
        verified_average_quality_score=verified_avg,
        all_generated_average_quality_score=all_gen_avg,
        overall_quality_grade=str(last_generation.get("quality_grade", "unrated")),
        quality_grade_distribution=dict(last_generation.get("grade_distribution", {})),
        category_distribution=dict(last_generation.get("category_distribution", {})),
        semantic_diversity_score=float(last_generation.get("diversity", {}).get("score", 0.0)),
        quality_recommendations=list(last_generation.get("recommendations", [])),
        validation_errors=list(last_generation.get("rejected_tasks", [])),
        analysis_duration_seconds=analysis_duration,
        generation_duration_seconds=generation_duration,
        validation_duration_seconds=validation_duration,
        total_duration_seconds=total_duration,
        files_processed=files_scanned,
        tasks_per_second=tasks_per_sec,
        timing_stats=timing_stats,
        task_evaluations=evaluations,
        baseline_comparison=baseline,
        sample_tasks=sample_tasks,
    )


def run_benchmark_suite(
    repositories: Sequence[str | Path | dict[str, str]] | None = None,
    fixtures_dir: str | Path = "benchmarks/fixtures",
    count: int = 4,
    repetitions: int = 1,
    include_baseline: bool = True,
) -> BenchmarkSuiteResult:
    """Run benchmarks across multiple repositories and compute aggregate metrics."""
    targets: list[tuple[str | None, Path]] = []
    if repositories is None:
        for entry in discover_benchmark_suite(fixtures_dir):
            targets.append((entry["fixture_id"], Path(entry["path"])))
    else:
        for item in repositories:
            if isinstance(item, dict):
                targets.append((item.get("fixture_id"), Path(item["path"])))
            else:
                path_obj = Path(item)
                targets.append((path_obj.name, path_obj))

    results = [
        run_repository_benchmark(
            repository_path=repo_path,
            count=count,
            repetitions=repetitions,
            fixture_id=fid,
            include_baseline=include_baseline,
        )
        for fid, repo_path in targets
    ]

    languages_covered = sorted({lang for res in results for lang in res.languages_detected})
    total_generated = sum(r.generated_task_count for r in results)
    total_verified = sum(r.verified_task_count for r in results)
    total_rejected = sum(r.rejected_task_count for r in results)
    overall_success = (
        round((total_verified / total_generated) * 100.0, 2) if total_generated > 0 else 0.0
    )

    verified_scores = [
        r.verified_average_quality_score
        for r in results
        if r.verified_average_quality_score is not None
    ]
    mean_verified = round(statistics.mean(verified_scores), 2) if verified_scores else None
    diversity_scores = [r.semantic_diversity_score for r in results]
    mean_diversity = round(statistics.mean(diversity_scores), 2) if diversity_scores else None

    grade_counter: Counter[str] = Counter()
    category_counter: Counter[str] = Counter()
    for res in results:
        grade_counter.update(res.quality_grade_distribution)
        category_counter.update(res.category_distribution)

    aggregate = AggregateBenchmarkMetrics(
        repositories_evaluated=len(results),
        languages_covered=languages_covered,
        total_files_scanned=sum(r.files_scanned for r in results),
        total_source_files_detected=sum(r.source_files_detected for r in results),
        total_test_files_detected=sum(r.test_files_detected for r in results),
        total_requested_tasks=sum(r.requested_task_count for r in results),
        total_generated_tasks=total_generated,
        total_verified_tasks=total_verified,
        total_rejected_tasks=total_rejected,
        overall_verification_success_rate=overall_success,
        mean_verified_quality_score=mean_verified,
        mean_diversity_score=mean_diversity,
        total_unsupported_warnings=sum(len(r.unsupported_analysis_warnings) for r in results),
        total_duration_seconds=round(sum(r.total_duration_seconds or 0.0 for r in results), 6),
        grade_distribution=dict(grade_counter),
        category_distribution=dict(category_counter),
    )

    return BenchmarkSuiteResult(
        benchmark_run_id=f"bench-{uuid4().hex[:8]}",
        timestamp_utc=datetime.now(UTC).isoformat(),
        repoforge_version=_get_repoforge_version(),
        git_commit=_get_git_commit(),
        python_version=platform.python_version(),
        operating_system=f"{platform.system()} {platform.release()}",
        configuration={
            "requested_tasks_per_repo": count,
            "repetitions": repetitions,
            "include_baseline": include_baseline,
        },
        repositories=results,
        aggregate=aggregate,
        limitations=[
            (
                "Non-Python structural analysis uses heuristic regex and brace matching "
                "rather than a full compiler AST."
            ),
            (
                "Automated quality scores and structural validation do not establish "
                "semantic correctness."
            ),
            (
                "Small local fixture repositories measure deterministic correctness "
                "rather than large-scale corpus latency."
            ),
        ],
    )
