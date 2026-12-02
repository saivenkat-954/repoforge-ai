from pathlib import Path

from repoforge.intelligence.file_discovery import (
    IGNORED_DIRS,
    is_within_root,
    iter_repository_files,
)


def _has_safe_dir(root: Path, name: str) -> bool:
    candidate = root / name
    return is_within_root(candidate, root) and candidate.is_dir()


def analyze_architecture(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    directories = []
    directory_counts = {}

    for directory in sorted(root.iterdir()):
        if directory.name in IGNORED_DIRS:
            continue

        if not is_within_root(directory, root) or not directory.is_dir():
            continue

        directories.append(directory.name)

        file_count = sum(1 for _ in iter_repository_files(directory))

        directory_counts[directory.name] = file_count

    return {
        "root_directories": directories,
        "directory_file_counts": directory_counts,
        "has_src": _has_safe_dir(root, "src"),
        "has_tests": _has_safe_dir(root, "tests"),
        "has_docs": _has_safe_dir(root, "docs"),
    }
