from collections import Counter
from pathlib import Path

IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".next",
    "target",
    "vendor",
}

LANGUAGES = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".go": "Go",
    ".java": "Java",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".c": "C",
}


def scan_repository(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    files: list[str] = []
    language_counts: Counter[str] = Counter()
    test_files: list[str] = []
    config_files: list[str] = []
    source_directories: set[str] = set()

    for path in root.rglob("*"):
        relative = path.relative_to(root)

        if any(part in IGNORED_DIRS for part in relative.parts):
            continue

        if not path.is_file():
            continue

        files.append(relative.as_posix())

        language = LANGUAGES.get(path.suffix.lower())

        if language:
            language_counts[language] += 1

        if "test" in path.name.lower() or "spec" in path.name.lower():
            test_files.append(relative.as_posix())

        if path.name in {
            "pyproject.toml",
            "package.json",
            "requirements.txt",
            "go.mod",
            "Cargo.toml",
            "pom.xml",
            "build.gradle",
            "build.gradle.kts",
            "tsconfig.json",
            "CMakeLists.txt",
        }:
            config_files.append(relative.as_posix())

        if len(relative.parts) > 1:
            source_directories.add(relative.parts[0])

    return {
        "repository": root.name,
        "total_files": len(files),
        "languages": dict(language_counts),
        "test_files": sorted(test_files),
        "config_files": sorted(config_files),
        "source_directories": sorted(source_directories),
        "files": sorted(files),
    }
