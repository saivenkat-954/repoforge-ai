
from pathlib import Path
from typing import Any


IGNORED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    "dist",
    "build",
}


def _read_source_file(
    repository: Path,
    relative_path: str,
    max_chars: int = 12000,
) -> str:
    """Read a repository source file safely with a size limit."""

    path = (repository / relative_path).resolve()

    if not path.is_relative_to(repository.resolve()):
        return ""

    if any(part in IGNORED_DIRECTORIES for part in path.relative_to(repository.resolve()).parts):
        return ""

    if not path.is_file():
        return ""

    try:
        with path.open("r", encoding="utf-8", errors="replace") as file:
            return file.read(max_chars)
    except OSError:
        return ""


def build_context(
    repository_path: str | Path,
    report: dict[str, Any],
    max_files: int = 12,
) -> dict[str, Any]:
    """
    Build compact, repository-aware context from an intelligence report.
    """

    repository = Path(repository_path).resolve()

    if not repository.is_dir():
        raise ValueError("Repository path must be a valid directory")

    summary = report.get("summary", {})
    code_analysis = report.get("code_analysis", [])

    candidate_files = []
    test_files = []

    for item in code_analysis:
        relative_path = item.get("path", "")
        if not relative_path:
            continue

        path = Path(relative_path)

        if any(part in IGNORED_DIRECTORIES for part in path.parts):
            continue

        if path.name.startswith("test_") or "tests" in path.parts:
            test_files.append(relative_path)
            continue

        if path.suffix not in {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java"}:
            continue

        source = _read_source_file(repository, relative_path)

        if not source:
            continue

        functions = item.get("functions", [])
        classes = item.get("classes", [])
        imports = item.get("imports", [])

        # Prioritize files with meaningful code structure.
        score = (
            len(functions) * 2
            + len(classes) * 3
            + len(imports)
        )

        candidate_files.append({
            "path": relative_path,
            "score": score,
            "functions": [
                function.get("name")
                for function in functions
            ],
            "classes": [
                cls.get("name")
                for cls in classes
            ],
            "imports": imports,
            "source_excerpt": source,
        })

    candidate_files.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    languages = list(
        summary.get("languages", {}).keys()
    )

    frameworks = report.get("frameworks", [])
    dependencies = report.get("dependencies", [])

    capabilities = []

    framework_capabilities = {
        "FastAPI": "REST API development",
        "Django": "Web application development",
        "Flask": "Lightweight API development",
        "React": "Frontend development",
        "Next.js": "Full-stack web development",
        "Express.js": "Backend API development",
        "Pytest": "Automated testing",
        "Streamlit": "Interactive data applications",
    }

    for framework in frameworks:
        capability = framework_capabilities.get(framework)
        if capability and capability not in capabilities:
            capabilities.append(capability)

    if "Python" in languages:
        capabilities.append("Python software development")

    if test_files:
        capabilities.append("Test-driven feature development")

    return {
    "repository": report.get("repository", repository.name),
    "repository_path": str(repository),  # Add this
    "languages": languages,
    "frameworks": frameworks,
    "dependencies": dependencies,
    "available_capabilities": capabilities,
    "candidate_files": candidate_files[:max_files],
    "test_files": sorted(set(test_files)),
    "repository_summary": {
        "total_files": summary.get("total_files", 0),
        "functions": summary.get("functions", 0),
        "classes": summary.get("classes", 0),
    },
}
