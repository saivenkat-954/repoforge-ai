from collections import Counter
from pathlib import Path

from repoforge.intelligence.file_discovery import (
    IGNORED_DIRS as IGNORED_DIRS,
)
from repoforge.intelligence.file_discovery import (
    iter_repository_files,
)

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

TEST_FILE_PATTERNS = (
    "test_",
    "_test.py",
    "_test.go",
    "_test.c",
    "_test.cpp",
    "_test.cc",
    "test.java",
    "tests.java",
    ".test.js",
    ".test.jsx",
    ".test.ts",
    ".test.tsx",
    ".test.go",
    ".test.java",
    ".spec.js",
    ".spec.jsx",
    ".spec.ts",
    ".spec.tsx",
)

TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__"})

CONFIG_FILENAMES = frozenset(
    {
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
    }
)


def _is_test_file(relative: Path) -> bool:
    """Identify test files without false positives on names like latest.py or inspector.py."""
    name = relative.name.lower()
    if name == "__init__.py":
        return False

    if any(name.startswith(pattern) or name.endswith(pattern) for pattern in TEST_FILE_PATTERNS):
        return True

    if ".test." in name or ".spec." in name:
        return True

    if (
        any(part.lower() in TEST_DIR_NAMES for part in relative.parts[:-1])
        and relative.suffix.lower() in LANGUAGES
    ):
        return True

    return False


def scan_repository(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    files: list[str] = []
    language_counts: Counter[str] = Counter()
    test_files: list[str] = []
    config_files: list[str] = []
    source_directories: set[str] = set()

    for path in iter_repository_files(root):
        relative = path.relative_to(root)

        files.append(relative.as_posix())

        language = LANGUAGES.get(path.suffix.lower())

        if language:
            language_counts[language] += 1

        if _is_test_file(relative):
            test_files.append(relative.as_posix())

        if path.name in CONFIG_FILENAMES:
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
