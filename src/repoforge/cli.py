import argparse
import sys
from pathlib import Path

from repoforge.benchmarking.benchmark_runner import run_benchmark_suite
from repoforge.benchmarking.report_generator import export_benchmark_reports
from repoforge.exporter import export_report
from repoforge.pipeline import run_pipeline
from repoforge.verification.models import VerificationStatus
from repoforge.verification.reporting import export_verification_reports
from repoforge.verification.verification_runner import verify_repository


def generate_command(args):
    repository = Path(args.repo).expanduser().resolve()
    output_directory = Path(args.output).expanduser().resolve()

    try:
        if not repository.exists() or not repository.is_dir():
            raise ValueError(f"Invalid repository directory: {repository}")

        print("\n===================================")
        print("           REPOFORGE AI")
        print("     Coding Task Generation Engine")
        print("===================================\n")

        print(f"[1/4] Analyzing repository: {repository}")

        result = run_pipeline(
            repository_path=repository,
            count=args.count,
        )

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
        print(f"\nRepoForge error: {error}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return 1


def benchmark_command(args):
    output_directory = Path(args.output).expanduser().resolve()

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
        print(f"\nRepoForge benchmark error: {error}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return 1


def verify_command(args):
    repository = Path(args.repo).expanduser().resolve()
    task_file = Path(args.task_file).expanduser().resolve() if args.task_file else None
    output_path = Path(args.output).expanduser().resolve()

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
                print(f"- {detail}")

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

    except (ValueError, OSError) as error:
        print(f"\nRepoForge verify error: {error}", file=sys.stderr)
        return 1

    except Exception as error:
        print(
            f"\nUnexpected error: {type(error).__name__}: {error}",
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

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
