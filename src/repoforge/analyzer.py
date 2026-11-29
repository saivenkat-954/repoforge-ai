
from pathlib import Path

from repoforge.scanner import scan_repository

from repoforge.intelligence.ast_analyzer import (
    analyze_python_repository,
)

from repoforge.intelligence.language_analyzer import (
    analyze_multilanguage_repository,
)

from repoforge.intelligence.framework_detector import (
    detect_frameworks,
)

from repoforge.intelligence.architecture import (
    analyze_architecture,
)


def analyze_repository(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    scan = scan_repository(str(root))

    ast_report = analyze_python_repository(str(root))
    for item in ast_report["files"]:
        item.setdefault("language", "Python")
        item.setdefault("analysis_mode", "ast")

    multi_report = analyze_multilanguage_repository(str(root))

    all_code_files = ast_report["files"] + multi_report["files"]

    unsupported_analysis = []
    for item in all_code_files:
        for err in item.get("errors", []):
            unsupported_analysis.append({
                "path": item.get("path", item.get("file")),
                "language": item.get("language", "Unknown"),
                "reason": err,
            })

    framework_report = detect_frameworks(str(root))

    architecture_report = analyze_architecture(str(root))

    return {
        "repository": scan["repository"],
        "summary": {
            "total_files": scan["total_files"],
            "languages": scan["languages"],
            "python_files": ast_report["total_python_files"],
            "analyzed_files": len(all_code_files),
            "functions": (
                ast_report["total_functions"] + multi_report["total_functions"]
            ),
            "classes": (
                ast_report["total_classes"] + multi_report["total_classes"]
            ),
        },
        "frameworks": framework_report["frameworks"],
        "dependencies": framework_report["dependencies"],
        "testing": {
            "test_files": scan["test_files"],
        },
        "architecture": architecture_report,
        "code_analysis": all_code_files,
        "unsupported_analysis": unsupported_analysis,
        "config_files": scan["config_files"],
    }
