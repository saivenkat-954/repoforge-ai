"""Export benchmark results to JSON, CSV, and Markdown formats."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from repoforge.benchmarking.result_schema import BenchmarkSuiteResult
from repoforge.exporter import _prepare_output_file


def export_benchmark_json(
    suite_result: BenchmarkSuiteResult,
    output_dir: Path,
) -> Path:
    output_file = _prepare_output_file(output_dir, "benchmark_results.json")
    output_file.write_text(
        json.dumps(suite_result.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return output_file


def export_benchmark_csv(
    suite_result: BenchmarkSuiteResult,
    output_dir: Path,
) -> Path:
    output_file = _prepare_output_file(output_dir, "benchmark_summary.csv")
    fieldnames = [
        "fixture_id",
        "repository_name",
        "pipeline_status",
        "languages_detected",
        "frameworks_detected",
        "files_scanned",
        "source_files_detected",
        "test_files_detected",
        "requested_task_count",
        "generated_task_count",
        "verified_task_count",
        "rejected_task_count",
        "verification_success_rate",
        "verified_average_quality_score",
        "overall_quality_grade",
        "semantic_diversity_score",
        "unsupported_warnings_count",
        "total_duration_seconds",
        "tasks_per_second",
    ]

    with output_file.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for repo in suite_result.repositories:
            writer.writerow(
                {
                    "fixture_id": repo.fixture_id,
                    "repository_name": repo.repository_name,
                    "pipeline_status": repo.pipeline_status,
                    "languages_detected": "; ".join(repo.languages_detected),
                    "frameworks_detected": "; ".join(repo.frameworks_detected),
                    "files_scanned": repo.files_scanned,
                    "source_files_detected": repo.source_files_detected,
                    "test_files_detected": repo.test_files_detected,
                    "requested_task_count": repo.requested_task_count,
                    "generated_task_count": repo.generated_task_count,
                    "verified_task_count": repo.verified_task_count,
                    "rejected_task_count": repo.rejected_task_count,
                    "verification_success_rate": repo.verification_success_rate,
                    "verified_average_quality_score": (
                        repo.verified_average_quality_score
                        if repo.verified_average_quality_score is not None
                        else ""
                    ),
                    "overall_quality_grade": repo.overall_quality_grade,
                    "semantic_diversity_score": repo.semantic_diversity_score,
                    "unsupported_warnings_count": len(repo.unsupported_analysis_warnings),
                    "total_duration_seconds": (
                        repo.total_duration_seconds
                        if repo.total_duration_seconds is not None
                        else ""
                    ),
                    "tasks_per_second": (
                        repo.tasks_per_second if repo.tasks_per_second is not None else ""
                    ),
                }
            )

    return output_file


def export_evaluation_rubric_markdown(output_dir: Path) -> Path:
    output_file = _prepare_output_file(output_dir, "evaluation_rubric.md")
    lines = [
        "# RepoForge AI — Task Quality Evaluation Rubric",
        "",
        "## Evaluation Dimensions",
        "",
        "| Dimension | Automated Signal | Scale | Description |",
        "| :--- | :--- | :--- | :--- |",
        (
            "| **Specificity** | `instruction_clarity` | 0–100 | "
            "Identifies concrete symbols, files, and requirements without vague boilerplate. |"
        ),
        (
            "| **Repository Relevance** | `repository_relevance` | 0–100 | "
            "Grounded in candidate and test files discovered by repository intelligence. |"
        ),
        (
            "| **Actionability** | `task_completeness` | 0–100 | "
            "Provides complete title, description, difficulty, files, "
            "requirements, criteria, and scenarios. |"
        ),
        (
            "| **Acceptance Criteria** | `acceptance_criteria` | 0–100 | "
            "States measurable, observable outcomes (return values, errors, state changes). |"
        ),
        (
            "| **Testability** | `testability` | 0–100 | "
            "Includes concrete, reproducible test scenarios. |"
        ),
        (
            "| **Originality** | `semantic_originality_penalty` | 0–100 | "
            "Measures distinctiveness against other tasks in the same batch (`SequenceMatcher`). |"
        ),
        (
            "| **Correctness** | Human Review Required | Manual | "
            "Confirms the task accurately reflects runtime semantics and intended behavior. |"
        ),
        "",
        "## Important Distinctions",
        "",
        (
            "- **Structural Validation (`validator.py`)** verifies schema conformance, "
            "repository-relative file existence, non-empty specificity, "
            "and near-duplicate rejection."
        ),
        (
            "- **Automated Quality Scoring (`scorer.py`)** measures heuristic clarity, "
            "relevance, criteria observability, testability, difficulty calibration, "
            "and completeness."
        ),
        (
            "- **Human Evaluation** is required to establish semantic correctness; "
            "automated scores never claim proof of runtime correctness."
        ),
    ]
    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_file


def export_benchmark_markdown(
    suite_result: BenchmarkSuiteResult,
    output_dir: Path,
) -> Path:
    output_file = _prepare_output_file(output_dir, "benchmark_report.md")
    agg = suite_result.aggregate

    lines = [
        "# RepoForge AI — Benchmark Report",
        "",
        f"- **Benchmark Run ID:** `{suite_result.benchmark_run_id}`",
        f"- **Timestamp (UTC):** {suite_result.timestamp_utc}",
        f"- **RepoForge Version:** {suite_result.repoforge_version}",
        f"- **Git Commit:** `{suite_result.git_commit}`",
        f"- **Python Version:** {suite_result.python_version}",
        f"- **Operating System:** {suite_result.operating_system}",
        f"- **Configuration:** {json.dumps(suite_result.configuration)}",
        "",
        "## Aggregate Summary",
        "",
        f"- Repositories evaluated: {agg.repositories_evaluated}",
        f"- Languages covered: {', '.join(agg.languages_covered) or 'None'}",
        f"- Total files scanned: {agg.total_files_scanned}",
        f"- Total source files analyzed: {agg.total_source_files_detected}",
        f"- Total test files detected: {agg.total_test_files_detected}",
        f"- Total tasks generated / verified / rejected: "
        f"{agg.total_generated_tasks} / {agg.total_verified_tasks} / {agg.total_rejected_tasks}",
        f"- Overall verification success rate: {agg.overall_verification_success_rate}%",
        f"- Mean verified quality score: {agg.mean_verified_quality_score}",
        f"- Mean semantic diversity score: {agg.mean_diversity_score}",
        f"- Unsupported analysis warnings: {agg.total_unsupported_warnings}",
        f"- Total wall-clock duration (s): {agg.total_duration_seconds}",
        "",
        "## Per-Repository Results",
        "",
        (
            "| Fixture | Languages | Generated | Verified | Rejected | "
            "Success Rate | Verified Avg Score | Diversity | Median Time (s) |"
        ),
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for repo in suite_result.repositories:
        langs = ", ".join(repo.languages_detected) or "None"
        v_score = (
            f"{repo.verified_average_quality_score:.2f}"
            if repo.verified_average_quality_score is not None
            else "N/A"
        )
        t_med = (
            f"{repo.timing_stats.median_seconds:.4f}"
            if repo.timing_stats.median_seconds is not None
            else "N/A"
        )
        lines.append(
            f"| `{repo.fixture_id}` | {langs} | {repo.generated_task_count} | "
            f"{repo.verified_task_count} | {repo.rejected_task_count} | "
            f"{repo.verification_success_rate}% | {v_score} | "
            f"{repo.semantic_diversity_score} | {t_med} |"
        )

    lines.extend(["", "## Baseline Comparison (File-Only Templates vs. RepoForge)", ""])
    lines.append(
        "| Fixture | RepoForge Verified | Baseline Verified | "
        "RepoForge Avg Score | Baseline Avg Score |"
    )
    lines.append("| :--- | ---: | ---: | ---: | ---: |")
    for repo in suite_result.repositories:
        base = repo.baseline_comparison
        rf_score = (
            f"{repo.verified_average_quality_score:.2f}"
            if repo.verified_average_quality_score is not None
            else "N/A"
        )
        b_ver = str(base.verified_count) if base else "N/A"
        b_score = (
            f"{base.verified_average_quality_score:.2f}"
            if base and base.verified_average_quality_score is not None
            else "N/A"
        )
        lines.append(
            f"| `{repo.fixture_id}` | {repo.verified_task_count} | {b_ver} | "
            f"{rf_score} | {b_score} |"
        )

    lines.extend(["", "## Limitations", ""])
    for limitation in suite_result.limitations:
        lines.append(f"- {limitation}")

    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_file


def export_benchmark_reports(
    suite_result: BenchmarkSuiteResult,
    output_directory: str | Path = "benchmarks/results",
) -> dict[str, str]:
    """Export JSON, CSV, Markdown benchmark report, and evaluation rubric."""
    output_dir = Path(output_directory)
    for filename in (
        "benchmark_results.json",
        "benchmark_summary.csv",
        "benchmark_report.md",
        "evaluation_rubric.md",
    ):
        _prepare_output_file(output_dir, filename)

    json_path = export_benchmark_json(suite_result, output_dir)
    csv_path = export_benchmark_csv(suite_result, output_dir)
    md_path = export_benchmark_markdown(suite_result, output_dir)
    rubric_path = export_evaluation_rubric_markdown(output_dir)

    return {
        "json": str(json_path.resolve()),
        "csv": str(csv_path.resolve()),
        "markdown": str(md_path.resolve()),
        "rubric": str(rubric_path.resolve()),
    }
