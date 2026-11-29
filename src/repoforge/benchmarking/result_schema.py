"""Pydantic schemas for RepoForge AI benchmarking and evaluation results."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TimingStats(BaseModel):
    repetitions: int = 1
    min_seconds: float | None = None
    median_seconds: float | None = None
    max_seconds: float | None = None


class BaselineComparison(BaseModel):
    strategy: str = "file_only_round_robin_templates"
    generated_count: int = 0
    verified_count: int = 0
    rejected_count: int = 0
    verification_success_rate: float = 0.0
    verified_average_quality_score: float | None = None
    semantic_diversity_score: float = 0.0
    evidence_grounded_tasks: int = 0
    limitations: str = (
        "Baseline selects candidate files without AST/structural intelligence or "
        "evidence detection; it measures structural grounding rather than semantic correctness."
    )


class TaskEvaluationRecord(BaseModel):
    task_id: str
    title: str
    category: str
    validation_passed: bool
    automated_quality_score: float | None = None
    automated_grade: str = "unrated"
    dimensions: dict[str, float] = Field(default_factory=dict)
    semantic_originality_penalty: float = 0.0
    correctness_status: str = "requires_human_review"
    human_review_required: bool = True
    human_review_notes: str = (
        "Automated structural validation and heuristic scoring do not prove "
        "semantic correctness against runtime behavior."
    )


class RepositoryBenchmarkResult(BaseModel):
    fixture_id: str
    repository_name: str
    repository_path: str
    pipeline_status: str

    # Repository analysis
    files_scanned: int = 0
    source_files_detected: int = 0
    test_files_detected: int = 0
    languages_detected: list[str] = Field(default_factory=list)
    frameworks_detected: list[str] = Field(default_factory=list)
    unsupported_analysis_warnings: list[dict[str, Any]] = Field(default_factory=list)

    # Task generation & validation
    requested_task_count: int = 0
    generated_task_count: int = 0
    verified_task_count: int = 0
    rejected_task_count: int = 0
    verification_success_rate: float = 0.0

    # Task quality
    verified_average_quality_score: float | None = None
    all_generated_average_quality_score: float | None = None
    overall_quality_grade: str = "unrated"
    quality_grade_distribution: dict[str, int] = Field(default_factory=dict)
    category_distribution: dict[str, int] = Field(default_factory=dict)
    semantic_diversity_score: float = 0.0
    quality_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    validation_errors: list[dict[str, Any]] = Field(default_factory=list)

    # Performance
    analysis_duration_seconds: float | None = None
    generation_duration_seconds: float | None = None
    validation_duration_seconds: float | None = None
    total_duration_seconds: float | None = None
    files_processed: int = 0
    tasks_per_second: float | None = None
    timing_stats: TimingStats = Field(default_factory=TimingStats)

    # Evaluation & baseline
    task_evaluations: list[TaskEvaluationRecord] = Field(default_factory=list)
    baseline_comparison: BaselineComparison | None = None
    sample_tasks: list[dict[str, Any]] = Field(default_factory=list)


class AggregateBenchmarkMetrics(BaseModel):
    repositories_evaluated: int = 0
    languages_covered: list[str] = Field(default_factory=list)
    total_files_scanned: int = 0
    total_source_files_detected: int = 0
    total_test_files_detected: int = 0
    total_requested_tasks: int = 0
    total_generated_tasks: int = 0
    total_verified_tasks: int = 0
    total_rejected_tasks: int = 0
    overall_verification_success_rate: float = 0.0
    mean_verified_quality_score: float | None = None
    mean_diversity_score: float | None = None
    total_unsupported_warnings: int = 0
    total_duration_seconds: float = 0.0
    grade_distribution: dict[str, int] = Field(default_factory=dict)
    category_distribution: dict[str, int] = Field(default_factory=dict)


class BenchmarkSuiteResult(BaseModel):
    benchmark_run_id: str
    timestamp_utc: str
    repoforge_version: str
    git_commit: str
    python_version: str
    operating_system: str
    configuration: dict[str, Any] = Field(default_factory=dict)
    repositories: list[RepositoryBenchmarkResult] = Field(default_factory=list)
    aggregate: AggregateBenchmarkMetrics = Field(default_factory=AggregateBenchmarkMetrics)
    limitations: list[str] = Field(default_factory=list)
