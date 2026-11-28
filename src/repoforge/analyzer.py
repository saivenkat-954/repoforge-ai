
from pathlib import Path

from repoforge.scanner import scan_repository

from repoforge.intelligence.ast_analyzer import (
    analyze_python_repository,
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

    framework_report = detect_frameworks(str(root))

    architecture_report = analyze_architecture(str(root))

    return {
        "repository": scan["repository"],
        "summary": {
            "total_files": scan["total_files"],
            "languages": scan["languages"],
            "python_files": ast_report["total_python_files"],
            "functions": ast_report["total_functions"],
            "classes": ast_report["total_classes"],
        },
        "frameworks": framework_report["frameworks"],
        "dependencies": framework_report["dependencies"],
        "testing": {
            "test_files": scan["test_files"],
        },
        "architecture": architecture_report,
        "code_analysis": ast_report["files"],
        "config_files": scan["config_files"],
    }
