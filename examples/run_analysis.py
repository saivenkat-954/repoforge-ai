
import json
import sys
from pathlib import Path

from repoforge.analyzer import analyze_repository


def main():
    if len(sys.argv) < 2:
        print("Usage: python examples/run_analysis.py <repository_path>")
        sys.exit(1)

    repository_path = Path(sys.argv[1]).resolve()

    report = analyze_repository(repository_path)

    print(json.dumps(report, indent=2))

    output_dir = Path("examples/sample_output")
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "intelligence_report.json"

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=2)

    print(f"\nReport saved successfully: {output_file}")


if __name__ == "__main__":
    main()
