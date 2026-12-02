import argparse
import csv
import json
from pathlib import Path

import pytest

from repoforge import cli
from repoforge.benchmarking.benchmark_runner import (
    run_benchmark_suite,
    run_repository_benchmark,
)
from repoforge.benchmarking.evaluation import evaluate_task_rubric
from repoforge.benchmarking.report_generator import export_benchmark_reports
from repoforge.benchmarking.repository_suite import discover_benchmark_suite


def test_discover_benchmark_suite_finds_all_fixtures():
    suite = discover_benchmark_suite("benchmarks/fixtures")
    fixture_ids = {item["fixture_id"] for item in suite}
    assert {
        "python_service",
        "js_ts_web",
        "go_api",
        "java_backend",
        "c_cpp_engine",
        "polyglot_mixed",
    }.issubset(fixture_ids)


def test_discover_benchmark_suite_rejects_missing_dir(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        discover_benchmark_suite(tmp_path / "missing")


def test_run_repository_benchmark_captures_metrics_and_timing():
    result = run_repository_benchmark(
        "benchmarks/fixtures/python_service",
        count=3,
        repetitions=2,
        include_baseline=True,
    )
    assert result.fixture_id == "python_service"
    assert "Python" in result.languages_detected
    assert result.generated_task_count == 3
    assert result.verified_task_count == 3
    assert result.rejected_task_count == 0
    assert result.verification_success_rate == 100.0
    assert result.verified_average_quality_score is not None
    assert result.timing_stats.repetitions == 2
    assert result.timing_stats.min_seconds is not None
    assert result.timing_stats.median_seconds is not None
    assert result.timing_stats.max_seconds is not None
    assert (
        result.timing_stats.min_seconds
        <= result.timing_stats.median_seconds
        <= result.timing_stats.max_seconds
    )
    assert result.baseline_comparison is not None
    assert result.baseline_comparison.evidence_grounded_tasks == 0


def test_run_repository_benchmark_rejects_invalid_repetitions():
    with pytest.raises(ValueError, match="positive integer"):
        run_repository_benchmark("benchmarks/fixtures/python_service", repetitions=0)


def test_run_repository_benchmark_handles_empty_repository_safely(tmp_path):
    (tmp_path / "empty.py").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="candidate source files"):
        run_repository_benchmark(tmp_path, count=2)


def test_run_benchmark_suite_covers_all_seven_languages_and_malformed_warning():
    suite_result = run_benchmark_suite(
        fixtures_dir="benchmarks/fixtures",
        count=4,
        repetitions=1,
        include_baseline=False,
    )
    assert suite_result.aggregate.repositories_evaluated == 6
    assert set(suite_result.aggregate.languages_covered) == {
        "C",
        "C++",
        "Go",
        "Java",
        "JavaScript",
        "Python",
        "TypeScript",
    }
    assert suite_result.aggregate.total_unsupported_warnings >= 1
    assert suite_result.aggregate.mean_verified_quality_score is not None


def test_export_benchmark_reports_writes_json_csv_markdown_and_rubric(tmp_path):
    suite_result = run_benchmark_suite(
        repositories=["benchmarks/fixtures/go_api"],
        count=2,
        repetitions=1,
        include_baseline=True,
    )
    files = export_benchmark_reports(suite_result, output_directory=tmp_path)

    json_path = Path(files["json"])
    csv_path = Path(files["csv"])
    md_path = Path(files["markdown"])
    rubric_path = Path(files["rubric"])

    assert json_path.exists()
    assert csv_path.exists()
    assert md_path.exists()
    assert rubric_path.exists()

    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["aggregate"]["repositories_evaluated"] == 1

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["fixture_id"] == "go_api"

    md_text = md_path.read_text(encoding="utf-8")
    assert "# RepoForge AI — Benchmark Report" in md_text
    assert "## Baseline Comparison" in md_text

    rubric_text = rubric_path.read_text(encoding="utf-8")
    assert "Human Review Required" in rubric_text


def test_evaluate_task_rubric_requires_human_review():
    task = {
        "task_id": "RF-TEST01",
        "title": "Add path containment check in export_invoice",
        "description": (
            "Validate requested filename in `src/orders.py` so `export_invoice` "
            "rejects paths outside the invoice directory."
        ),
        "difficulty": "medium",
        "category": "security",
        "relevant_files": ["src/orders.py"],
        "requirements": [
            "Resolve path relative to allowed invoice directory in `src/orders.py`.",
            "Raise ValueError when path escapes directory.",
        ],
        "acceptance_criteria": [
            {"description": "Traversal paths raise ValueError before reading."},
            {"description": "Valid invoice filenames return file contents."},
        ],
        "test_scenarios": [
            "Pass ../secret.txt and assert ValueError is raised.",
            "Pass valid.txt and assert contents are returned.",
        ],
    }
    record = evaluate_task_rubric(task, repository_context=None, validation_passed=True)
    assert record.human_review_required is True
    assert record.correctness_status == "requires_human_review"
    assert set(record.dimensions) == {
        "specificity",
        "repository_relevance",
        "actionability",
        "acceptance_criteria",
        "testability",
        "originality",
    }


def test_cli_benchmark_command_runs_single_repo(tmp_path):
    args = argparse.Namespace(
        suite=None,
        repo="benchmarks/fixtures/python_service",
        fixtures_dir="benchmarks/fixtures",
        count=3,
        repetitions=1,
        output=str(tmp_path),
        no_baseline=False,
    )
    exit_code = cli.benchmark_command(args)
    assert exit_code == 0
    assert (tmp_path / "benchmark_results.json").exists()
    assert (tmp_path / "benchmark_summary.csv").exists()
    assert (tmp_path / "benchmark_report.md").exists()
    assert (tmp_path / "evaluation_rubric.md").exists()


def test_python_service_benchmark_remains_three_of_three_verified_without_baseline():
    result = run_repository_benchmark(
        "benchmarks/fixtures/python_service",
        count=3,
        repetitions=1,
        include_baseline=False,
    )

    assert result.generated_task_count == 3
    assert result.verified_task_count == 3
    assert result.rejected_task_count == 0
    assert result.verification_success_rate == 100.0
    assert result.baseline_comparison is None


@pytest.mark.parametrize(
    "blocked_file",
    [
        "benchmark_results.json",
        "benchmark_summary.csv",
        "benchmark_report.md",
        "evaluation_rubric.md",
    ],
)
def test_export_benchmark_reports_rejects_symlinks_without_partial_writes(
    tmp_path, monkeypatch, blocked_file
):
    """M-NEW-1: Reject symlinked dir, parent ancestor, and target benchmark report files."""
    suite_result = run_repository_benchmark(
        "benchmarks/fixtures/python_service",
        count=2,
        repetitions=1,
        include_baseline=False,
    )
    from repoforge.benchmarking.benchmark_runner import BenchmarkSuiteResult

    suite = BenchmarkSuiteResult(
        benchmark_run_id="bench-sym",
        timestamp_utc="2026-01-01T00:00:00+00:00",
        repoforge_version="1.0.0",
        git_commit="abc123",
        python_version="3.11",
        operating_system="Windows",
        configuration={},
        repositories=[suite_result],
        aggregate={
            "repositories_evaluated": 1,
            "languages_covered": ["Python"],
            "total_files_scanned": 1,
            "total_source_files_detected": 1,
            "total_test_files_detected": 1,
            "total_generated_tasks": 2,
            "total_verified_tasks": 2,
            "total_rejected_tasks": 0,
            "verification_success_rate": 100.0,
            "mean_verified_quality_score": 90.0,
            "mean_diversity_score": 80.0,
            "total_unsupported_warnings": 0,
            "total_duration_seconds": 0.1,
        },
        limitations=[],
    )

    sym_dir = tmp_path / "sym_bench_dir"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_benchmark_reports(suite, output_directory=sym_dir)

    sym_parent = tmp_path / "sym_bench_parent"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == sym_parent)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_benchmark_reports(suite, output_directory=sym_parent / "nested")

    out_dir = tmp_path / f"bench_{blocked_file}"
    out_dir.mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == out_dir / blocked_file)
    with pytest.raises(ValueError, match="symlinked output file"):
        export_benchmark_reports(suite, output_directory=out_dir)

    for candidate in (
        "benchmark_results.json",
        "benchmark_summary.csv",
        "benchmark_report.md",
        "evaluation_rubric.md",
    ):
        assert not (out_dir / candidate).exists()
