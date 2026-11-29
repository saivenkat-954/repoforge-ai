
import argparse
import sys
from pathlib import Path

from repoforge.pipeline import run_pipeline
from repoforge.exporter import export_report


def generate_command(args):
    repository = Path(args.repo).expanduser().resolve()
    output_directory = Path(args.output).expanduser().resolve()

    try:
        if not repository.exists() or not repository.is_dir():
            raise ValueError(
                f"Invalid repository directory: {repository}"
            )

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


def main():
    parser = argparse.ArgumentParser(
        prog="repoforge",
        description=(
            "Generate and validate coding tasks from software repositories."
        ),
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

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
