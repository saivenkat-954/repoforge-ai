
import json
from enum import Enum
from pathlib import Path

from repoforge.exporter import (
    export_json,
    export_markdown,
    export_report,
)


class SampleDifficulty(str, Enum):
    EASY = "easy"


def sample_report():
    return {
        "project": "RepoForge AI",
        "repository": "sample-repository",
        "pipeline_status": "completed",
        "context_summary": {
            "languages": ["Python"],
            "frameworks": ["FastAPI"],
            "candidate_files": 3,
            "test_files": 2,
        },
        "generation": {
            "requested_count": 1,
            "generated_count": 1,
            "verified_count": 1,
            "rejected_count": 0,
            "average_quality_score": 95.0,
            "quality_grade": "excellent",
            "validation_status": "completed",
            "validation": {"passed": True},
            "tasks": [
                {
                    "task_id": "TASK-001",
                    "title": "Improve repository validation",
                    "description": "Improve validation for repository input paths.",
                    "difficulty": "easy",
                    "category": "bug_fix",
                    "quality_score": 95,
                    "quality_grade": "excellent",
                    "relevant_files": ["src/validator.py"],
                    "requirements": ["Reject invalid repository paths."],
                    "acceptance_criteria": [
                        {"description": "Invalid paths must be rejected."}
                    ],
                    "test_scenarios": [
                        "Test with an invalid repository path."
                    ],
                    "quality_recommendations": [],
                }
            ],
        },
    }


def test_export_json_creates_valid_json(tmp_path):
    report = sample_report()
    report["sample_enum"] = SampleDifficulty.EASY
    report["sample_path"] = Path("src/validator.py")

    output_file = export_json(report, tmp_path)

    assert output_file.exists()

    exported = json.loads(output_file.read_text(encoding="utf-8"))

    assert exported["project"] == "RepoForge AI"
    assert exported["sample_enum"] == "easy"
    assert exported["sample_path"] == "src/validator.py"


def test_export_markdown_contains_report_details(tmp_path):
    report = sample_report()

    output_file = export_markdown(report, tmp_path)

    assert output_file.exists()

    content = output_file.read_text(encoding="utf-8")

    assert "# RepoForge AI — Coding Task Report" in content
    assert "Improve repository validation" in content
    assert "src/validator.py" in content
    assert "Reject invalid repository paths." in content
    assert "Validation passed: True" in content


def test_export_report_creates_both_files(tmp_path):
    report = sample_report()

    files = export_report(report, tmp_path)

    json_file = Path(files["json"])
    markdown_file = Path(files["markdown"])

    assert json_file.exists()
    assert markdown_file.exists()
    assert json_file.name == "tasks.json"
    assert markdown_file.name == "report.md"


def test_export_markdown_includes_rejected_tasks_and_unsupported_warnings(tmp_path):
    report = sample_report()
    report["pipeline_status"] = "completed_with_warnings"
    report["context_summary"]["unsupported_analysis"] = [
        {"path": "broken.js", "language": "JavaScript", "reason": "Unbalanced braces detected."}
    ]
    report["generation"]["rejected_count"] = 1
    report["generation"]["verification_success_rate"] = 50.0
    report["generation"]["rejected_tasks"] = [
        {
            "task_id": "RF-BAD001",
            "title": "Duplicate refactor task",
            "errors": ["Task is a duplicate or near-duplicate of an earlier accepted task"],
            "duplicate_of": {"task_id": "RF-BAD001", "similar_to": "TASK-001", "similarity": 0.91},
        }
    ]
    report["generation"]["validation"] = {
        "passed": 1,
        "duplicate_pairs": [
            {"task_id": "RF-BAD001", "similar_to": "TASK-001", "similarity": 0.91}
        ],
    }

    output_file = export_markdown(report, tmp_path)
    content = output_file.read_text(encoding="utf-8")

    assert "## Rejected Tasks" in content
    assert "RF-BAD001" in content
    assert "Duplicate of: `TASK-001` (similarity: 0.91)" in content
    assert "## Analysis Limitations & Warnings" in content
    assert "broken.js" in content
    assert "Verification success rate: 50.0%" in content
