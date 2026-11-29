"""Discovery of local benchmark fixture repositories."""

from __future__ import annotations

from pathlib import Path

DEFAULT_FIXTURES_DIR = Path("benchmarks/fixtures")


def discover_benchmark_suite(
    fixtures_dir: str | Path = DEFAULT_FIXTURES_DIR,
) -> list[dict[str, str]]:
    """Return sorted benchmark repository descriptors from a fixtures directory."""
    root = Path(fixtures_dir).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Benchmark fixtures directory does not exist: {root}")

    suite: list[dict[str, str]] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.is_dir() and not entry.name.startswith("."):
            suite.append(
                {
                    "fixture_id": entry.name,
                    "path": str(entry),
                }
            )

    if not suite:
        raise ValueError(f"No benchmark fixture repositories found in: {root}")

    return suite
