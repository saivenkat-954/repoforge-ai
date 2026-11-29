import json
from enum import Enum
from pathlib import Path
from typing import Any


def _make_json_serializable(value: Any) -> Any:
    """Convert common Python objects into JSON-compatible values."""

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, Path):
        return value.as_posix()

    if hasattr(value, "model_dump"):
        return _make_json_serializable(value.model_dump(mode="json"))

    if isinstance(value, dict):
        return {
            str(key): _make_json_serializable(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [
            _make_json_serializable(item)
            for item in value
        ]

    return value


def export_json(
    report: dict[str, Any],
    output_directory: str | Path,
) -> Path:
    """Export the complete pipeline report as JSON."""

    output_dir = Path(output_directory)
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "tasks.json"

    serializable_report = _make_json_serializable(report)

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(
            serializable_report,
            file,
            indent=2,
            ensure_ascii=False,
        )

    return output_file


def export_markdown(
    report: dict[str, Any],
    output_directory: str | Path,
) -> Path:
    """Export a human-readable task generation report."""

    output_dir = Path(output_directory)
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "report.md"

    generation = report.get("generation", {})
    tasks = generation.get("tasks", [])
    context = report.get("context_summary", {})

    lines = [
        "# RepoForge AI — Coding Task Report",
        "",
        f"**Repository:** {report.get('repository', 'Unknown')}",
        f"**Pipeline status:** {report.get('pipeline_status', 'Unknown')}",
        "",
        "## Repository Intelligence",
        "",
        f"- Languages: {', '.join(context.get('languages', [])) or 'None detected'}",
        f"- Frameworks: {', '.join(context.get('frameworks', [])) or 'None detected'}",
        f"- Candidate source files: {context.get('candidate_files', 0)}",
        f"- Test files: {context.get('test_files', 0)}",
        "",
        "## Generation Summary",
        "",
        f"- Requested tasks: {generation.get('requested_count', 0)}",
        f"- Generated tasks: {generation.get('generated_count', 0)}",
        f"- Verified tasks: {generation.get('verified_count', 0)}",
        f"- Rejected tasks: {generation.get('rejected_count', 0)}",
        f"- Average quality score: {generation.get('average_quality_score', 0)}",
        f"- Quality grade: {generation.get('quality_grade', 'unrated')}",
        "",
        "## Generated Tasks",
        "",
    ]

    for index, task in enumerate(tasks, start=1):
        lines.extend([
            f"### {index}. {task.get('title', 'Untitled task')}",
            "",
            f"- **Task ID:** {task.get('task_id', 'N/A')}",
            f"- **Difficulty:** {task.get('difficulty', 'N/A')}",
            f"- **Category:** {task.get('category', 'N/A')}",
            f"- **Quality score:** {task.get('quality_score', 'N/A')}",
            f"- **Quality grade:** {task.get('quality_grade', 'N/A')}",
            "",
            task.get("description", "No description available."),
            "",
            "**Relevant files**",
            "",
        ])

        for path in task.get("relevant_files", []):
            lines.append(f"- `{path}`")

        lines.extend(["", "**Requirements**", ""])

        for requirement in task.get("requirements", []):
            lines.append(f"- {requirement}")

        lines.extend(["", "**Acceptance criteria**", ""])

        for criterion in task.get("acceptance_criteria", []):
            if isinstance(criterion, dict):
                description = criterion.get("description", "")
            else:
                description = str(criterion)

            lines.append(f"- {description}")

        lines.extend(["", "**Test scenarios**", ""])

        for scenario in task.get("test_scenarios", []):
            lines.append(f"- {scenario}")

        recommendations = task.get("quality_recommendations", [])

        if recommendations:
            lines.extend(["", "**Quality recommendations**", ""])

            for recommendation in recommendations:
                lines.append(f"- {recommendation}")

        lines.append("")

    lines.extend([
        "## Validation Summary",
        "",
        f"- Validation status: {generation.get('validation_status', 'Unknown')}",
    ])

    validation = generation.get("validation", {})
    lines.append(
        f"- Validation passed: {validation.get('passed', 'N/A')}"
    )

    unsupported = context.get("unsupported_analysis", [])
    if unsupported:
        lines.extend(["", "## Analysis Limitations & Warnings", ""])
        for item in unsupported:
            lines.append(
                f"- `{item.get('path', 'unknown')}` ({item.get('language', 'Unknown')}): {item.get('reason', '')}"
            )

    lines.append("")
    lines.append("---")
    lines.append("*Generated by RepoForge AI.*")

    output_file.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    return output_file


def export_report(
    report: dict[str, Any],
    output_directory: str | Path,
) -> dict[str, str]:
    """Export JSON and Markdown reports."""

    json_file = export_json(report, output_directory)
    markdown_file = export_markdown(report, output_directory)

    return {
        "json": str(json_file.resolve()),
        "markdown": str(markdown_file.resolve()),
    }
