import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from repoforge.agents import CodexAdapter
from repoforge.agents.codex import _redact
from repoforge.agents.workspace import WorkspaceCleanupError, WorkspaceError
from repoforge.benchmarking.benchmark_runner import run_benchmark_suite
from repoforge.benchmarking.report_generator import export_benchmark_reports
from repoforge.evaluation import (
    EvaluationStatus,
    evaluate_task,
    export_evaluation_reports,
)
from repoforge.exporter import _strip_temp_workspace_paths, export_report
from repoforge.pipeline import run_pipeline
from repoforge.task_generation.schemas import CodingTask
from repoforge.task_generation.task_generator import SUPPORTED_CATEGORIES
from repoforge.verification.models import VerificationStatus
from repoforge.verification.reporting import export_verification_reports
from repoforge.verification.verification_runner import (
    _load_tasks_from_file,
    verify_repository,
)


def _sanitize_cli_diagnostic(value: object) -> str:
    """Strip temp workspace paths and secrets from CLI diagnostic messages."""
    return _strip_temp_workspace_paths(_redact(str(value)))


def generate_command(args):
    repository = Path(args.repo).expanduser().resolve()
    output_directory = Path(args.output).expanduser()

    try:
        if not repository.exists() or not repository.is_dir():
            raise ValueError(f"Invalid repository directory: {repository}")

        print("\n===================================")
        print("           REPOFORGE AI")
        print("     Coding Task Generation Engine")
        print("===================================\n")

        print(f"[1/4] Analyzing repository: {repository}")

        pipeline_kwargs: dict[str, Any] = {
            "repository_path": repository,
            "count": args.count,
        }
        category = getattr(args, "category", None)
        if category is not None:
            pipeline_kwargs["category"] = category
        result = run_pipeline(**pipeline_kwargs)

        print("[2/4] Repository analysis completed")
        print("[3/4] Generating and validating tasks")

        generation = result["generation"]
        context = result.get("context_summary", {})
        languages = ", ".join(context.get("languages", [])) or "None detected"

        print(f"      Languages: {languages}")
        print(f"      Generated: {generation['generated_count']}")
        print(f"      Verified:  {generation['verified_count']}")
        print(f"      Rejected:  {generation['rejected_count']}")

        print("[4/4] Exporting reports")

        files = export_report(
            report=result,
            output_directory=output_directory,
        )

        diversity_score = generation.get("diversity", {}).get("score", 0.0)
        cat_dist = generation.get("category_distribution", {})
        cat_text = ", ".join(f"{k}={v}" for k, v in cat_dist.items()) or "none"

        print("\n========== RESULTS ==========")
        print(f"Repository:        {repository}")
        print(f"Languages:         {languages}")
        print(f"Pipeline status:   {result['pipeline_status']}")
        print(f"Success rate:      {generation.get('verification_success_rate', 0.0)}%")
        print(f"Quality grade:     {generation['quality_grade']}")
        print(f"Verified avg score:{generation['average_quality_score']}")
        print(f"Diversity score:   {diversity_score}")
        print(f"Categories:        {cat_text}")

        rejected_tasks = generation.get("rejected_tasks", [])
        if rejected_tasks:
            print("\n========== REJECTED TASKS ==========")
            for rej in rejected_tasks:
                tid = rej.get("task_id") or "Unknown"
                errs = "; ".join(rej.get("errors", []))
                print(f"- {tid}: {errs}")

        unsupported = context.get("unsupported_analysis", [])
        if unsupported:
            print("\n========== ANALYSIS WARNINGS ==========")
            for item in unsupported:
                print(
                    f"- {item.get('path', 'unknown')} "
                    f"({item.get('language', 'Unknown')}): {item.get('reason', '')}"
                )

        print("\n========== OUTPUT FILES ==========")
        for file_type, file_path in files.items():
            print(f"{file_type.upper()}: {file_path}")

        if result["pipeline_status"] == "completed":
            print("\nRepoForge execution completed successfully!")
            return 0

        print(
            "\nRepoForge completed with warnings. "
            "Review the generated report before using these tasks.",
            file=sys.stderr,
        )
        return 2

    except (ValueError, OSError) as error:
        print(f"\nRepoForge error: {_sanitize_cli_diagnostic(error)}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {_sanitize_cli_diagnostic(error)}",
            file=sys.stderr,
        )
        return 1


def benchmark_command(args):
    output_directory = Path(args.output).expanduser()

    try:
        if not args.suite and not args.repo:
            raise ValueError("Provide either --suite all or --repo <path>")

        repositories = None
        if args.repo:
            repo_path = Path(args.repo).expanduser().resolve()
            if not repo_path.exists() or not repo_path.is_dir():
                raise ValueError(f"Invalid repository directory: {repo_path}")
            repositories = [repo_path]

        print("\n===================================")
        print("      REPOFORGE AI BENCHMARK")
        print("===================================\n")

        suite_result = run_benchmark_suite(
            repositories=repositories,
            fixtures_dir=Path(args.fixtures_dir).expanduser().resolve(),
            count=args.count,
            repetitions=args.repetitions,
            include_baseline=not args.no_baseline,
        )

        files = export_benchmark_reports(suite_result, output_directory=output_directory)
        agg = suite_result.aggregate

        print(f"Benchmark Run ID:  {suite_result.benchmark_run_id}")
        print(f"Repositories:      {agg.repositories_evaluated}")
        print(f"Languages:         {', '.join(agg.languages_covered) or 'None'}")
        print(f"Generated:         {agg.total_generated_tasks}")
        print(f"Verified:          {agg.total_verified_tasks}")
        print(f"Rejected:          {agg.total_rejected_tasks}")
        print(f"Success rate:      {agg.overall_verification_success_rate}%")
        print(f"Mean verified avg: {agg.mean_verified_quality_score}")
        print(f"Mean diversity:    {agg.mean_diversity_score}")
        print(f"Warnings:          {agg.total_unsupported_warnings}")
        print(f"Total time (s):    {agg.total_duration_seconds}")

        print("\n========== OUTPUT FILES ==========")
        for file_type, file_path in files.items():
            print(f"{file_type.upper()}: {file_path}")

        return 0

    except (ValueError, OSError) as error:
        print(f"\nRepoForge benchmark error: {_sanitize_cli_diagnostic(error)}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {_sanitize_cli_diagnostic(error)}",
            file=sys.stderr,
        )
        return 1


def verify_command(args):
    repository = Path(args.repo).expanduser().resolve()
    task_file = Path(args.task_file).expanduser().resolve() if args.task_file else None
    output_path = Path(args.output).expanduser()

    try:
        if not repository.exists() or not repository.is_dir():
            raise ValueError(f"Invalid repository directory: {repository}")
        if args.timeout < 1:
            raise ValueError("Timeout must be a positive integer.")

        print("\n===================================")
        print("    REPOFORGE AI VERIFICATION")
        print("===================================\n")

        report = verify_repository(
            repository_path=repository,
            task_file=task_file,
            execute=not args.no_execute,
            timeout_seconds=args.timeout,
        )

        files = export_verification_reports(report, output_path=output_path)

        print(f"Verification ID:   {report.verification_id}")
        print(f"Repository:        {report.repository_identifier}")
        print(f"Overall status:    {report.verification_status.value}")
        print(f"Static validation: schema={report.schema_valid}, evidence={report.evidence_valid}")
        print(f"Test discovery:    {report.test_discovery_status.value}")
        print(f"Sandbox status:    {report.sandbox_status.value}")
        print(f"Execution status:  {report.execution_status.value}")
        print(f"Behavioral status: {report.behavioral_verification_status.value}")
        print(f"Human review req:  {report.requires_human_review}")

        if report.failure_details:
            print("\n========== FAILURES / BLOCKS ==========")
            for detail in report.failure_details:
                print(f"- {_sanitize_cli_diagnostic(detail)}")

        print("\n========== OUTPUT FILES ==========")
        for file_type, file_path in files.items():
            print(f"{file_type.upper()}: {file_path}")

        if report.verification_status in {
            VerificationStatus.FAILED,
            VerificationStatus.ERROR,
        }:
            return 1
        if report.verification_status in {
            VerificationStatus.BLOCKED,
            VerificationStatus.SKIPPED,
        }:
            return 2
        return 0

    except (ValueError, OSError, WorkspaceError, WorkspaceCleanupError) as error:
        print(f"\nRepoForge verify error: {_sanitize_cli_diagnostic(error)}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {_sanitize_cli_diagnostic(error)}",
            file=sys.stderr,
        )
        return 1


def _select_task_for_evaluation(
    task_file: Path,
    task_id: str | None = None,
) -> CodingTask:
    tasks = _load_tasks_from_file(task_file)
    verified_tasks: list[dict[str, Any]] = []

    raw_data = json.loads(task_file.read_text(encoding="utf-8"))
    if isinstance(raw_data, dict):
        generation = raw_data.get("generation")
        if isinstance(generation, dict):
            if isinstance(generation.get("verified_tasks"), list):
                verified_tasks = [
                    item for item in generation["verified_tasks"] if isinstance(item, dict)
                ]
            if isinstance(generation.get("tasks"), list):
                tasks = [item for item in generation["tasks"] if isinstance(item, dict)]

    ordered_candidates = verified_tasks + tasks if verified_tasks else tasks
    if not ordered_candidates:
        raise ValueError(f"No tasks found in task file: {task_file}")

    selected: dict[str, Any] | None = None
    if task_id is None:
        selected = ordered_candidates[0]
    else:
        for candidate in ordered_candidates:
            if candidate.get("task_id") == task_id:
                selected = candidate
                break
        if selected is None:
            raise ValueError(f"Task ID '{task_id}' was not found in {task_file}")

    validated = CodingTask.model_validate(selected)
    if not isinstance(validated, CodingTask):
        raise TypeError("Expected CodingTask from model_validate()")
    return validated


def evaluate_command(args):
    repository = Path(args.repo).expanduser().resolve()
    task_file = Path(args.task_file).expanduser().resolve()
    output_path = Path(args.output).expanduser()

    try:
        if not repository.exists() or not repository.is_dir():
            raise ValueError(f"Invalid repository directory: {repository}")
        if not task_file.exists() or not task_file.is_file():
            raise ValueError(f"Task file does not exist: {task_file}")
        if args.timeout < 1:
            raise ValueError("Codex timeout must be a positive integer.")
        if args.verify_timeout < 1:
            raise ValueError("Verification timeout must be a positive integer.")

        task = _select_task_for_evaluation(task_file, task_id=args.task_id)
        adapter = CodexAdapter(timeout_seconds=args.timeout)

        print("\n===================================")
        print("    REPOFORGE AI EVALUATION")
        print("===================================\n")

        report = asyncio.run(
            evaluate_task(
                repository_path=repository,
                task=task,
                adapter=adapter,
                verification_timeout_seconds=args.verify_timeout,
                execute_verification=not args.no_execute,
            )
        )

        files = export_evaluation_reports(report, output_path=output_path)
        changed = ", ".join(report.changed_files) if report.changed_files else "None"

        print(f"Evaluation ID:     {report.evaluation_id}")
        print(f"Repository:        {report.repository_identifier}")
        print(
            f"Task:              {report.task_id} — {_sanitize_cli_diagnostic(report.task_title)}"
        )
        print(f"Overall status:    {report.overall_status.value}")
        print(f"Agent status:      {report.agent_result.status.value}")
        print(f"Verification:      {report.verification_status.value}")
        print(f"Task correctness:  {report.task_correctness_status.value}")
        print(f"Changed files:     {changed}")
        print(f"Human review req:  {report.human_review_required}")
        if report.cleanup_warning:
            print(f"Cleanup warning:   {_sanitize_cli_diagnostic(report.cleanup_warning)}")

        print("\n========== OUTPUT FILES ==========")
        for file_type, file_path in files.items():
            print(f"{file_type.upper()}: {file_path}")

        if report.overall_status is EvaluationStatus.FAILED:
            return 1
        return 0

    except (ValueError, OSError, WorkspaceError, WorkspaceCleanupError) as error:
        print(f"\nRepoForge evaluate error: {_sanitize_cli_diagnostic(error)}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {_sanitize_cli_diagnostic(error)}",
            file=sys.stderr,
        )
        return 1


def main():
    parser = argparse.ArgumentParser(
        prog="repoforge",
        description=("Generate and validate coding tasks from software repositories."),
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    generate_parser = subparsers.add_parser(
        "generate",
        help="Analyze a repository and generate coding tasks.",
    )

    generate_parser.add_argument(
        "--repo",
        required=True,
        help="Path to the target repository.",
    )

    generate_parser.add_argument(
        "--count",
        type=int,
        choices=range(1, 7),
        default=5,
        metavar="1-6",
        help="Number of tasks to generate (1-6).",
    )

    generate_parser.add_argument(
        "--category",
        choices=SUPPORTED_CATEGORIES,
        default=None,
        help="Optional task category filter (for example, 'feature').",
    )

    generate_parser.add_argument(
        "--output",
        default="./output",
        help="Directory for generated reports.",
    )

    generate_parser.set_defaults(func=generate_command)

    benchmark_parser = subparsers.add_parser(
        "benchmark",
        help="Run reproducible benchmarks on fixture or target repositories.",
    )
    benchmark_parser.add_argument(
        "--suite",
        choices=["all"],
        help="Run the full benchmark fixture suite.",
    )
    benchmark_parser.add_argument(
        "--repo",
        help="Path to a single repository to benchmark.",
    )
    benchmark_parser.add_argument(
        "--fixtures-dir",
        default="benchmarks/fixtures",
        help="Directory containing benchmark fixture repositories.",
    )
    benchmark_parser.add_argument(
        "--count",
        type=int,
        choices=range(1, 7),
        default=4,
        metavar="1-6",
        help="Number of tasks to request per repository (1-6).",
    )
    benchmark_parser.add_argument(
        "--repetitions",
        type=int,
        default=1,
        help="Number of benchmark repetitions per repository.",
    )
    benchmark_parser.add_argument(
        "--output",
        default="./benchmarks/results",
        help="Directory for benchmark reports.",
    )
    benchmark_parser.add_argument(
        "--no-baseline",
        action="store_true",
        help="Skip the file-only baseline comparison.",
    )
    benchmark_parser.set_defaults(func=benchmark_command)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Run independent static and sandboxed behavioral verification.",
    )
    verify_parser.add_argument(
        "--repo",
        required=True,
        help="Path to the target repository.",
    )
    verify_parser.add_argument(
        "--task-file",
        help="Optional path to generated task JSON or tasks.json report.",
    )
    verify_parser.add_argument(
        "--output",
        default="./output",
        help="Output file (.json) or directory for verification reports.",
    )
    verify_parser.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="Sandbox execution timeout in seconds.",
    )
    verify_parser.add_argument(
        "--no-execute",
        action="store_true",
        help="Run static schema, evidence, and test discovery without sandbox execution.",
    )
    verify_parser.set_defaults(func=verify_command)

    evaluate_parser = subparsers.add_parser(
        "evaluate",
        help="Evaluate a coding agent on a task in an isolated workspace.",
    )
    evaluate_parser.add_argument(
        "--repo",
        required=True,
        help="Path to the target Git repository.",
    )
    evaluate_parser.add_argument(
        "--task-file",
        required=True,
        help="Path to a task JSON file, task list, or tasks.json report.",
    )
    evaluate_parser.add_argument(
        "--task-id",
        help="Optional task ID to select when task-file contains multiple tasks.",
    )
    evaluate_parser.add_argument(
        "--output",
        default="./output/evaluation",
        help="Output directory or .json file path for evaluation reports.",
    )
    evaluate_parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="Codex execution timeout in seconds (minimum 1).",
    )
    evaluate_parser.add_argument(
        "--verify-timeout",
        type=int,
        default=60,
        help="M9 verification timeout in seconds (minimum 1).",
    )
    evaluate_parser.add_argument(
        "--no-execute",
        action="store_true",
        help="Run static M9 verification without sandbox test execution.",
    )
    evaluate_parser.set_defaults(func=evaluate_command)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
