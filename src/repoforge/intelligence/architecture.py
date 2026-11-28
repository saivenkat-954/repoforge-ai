
from pathlib import Path


IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
}


def analyze_architecture(repo_path: str) -> dict:
    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        raise ValueError("Invalid repository directory")

    directories = []
    directory_counts = {}

    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue

        if directory.name in IGNORED_DIRS:
            continue

        directories.append(directory.name)

        file_count = sum(
            1
            for path in directory.rglob("*")
            if path.is_file()
            and not any(
                part in IGNORED_DIRS
                for part in path.relative_to(directory).parts
            )
        )

        directory_counts[directory.name] = file_count

    return {
        "root_directories": directories,
        "directory_file_counts": directory_counts,
        "has_src": (root / "src").is_dir(),
        "has_tests": (root / "tests").is_dir(),
        "has_docs": (root / "docs").is_dir(),
    }
