"""Shared, symlink-safe repository file discovery utilities."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Collection, Iterator
from pathlib import Path

MAX_FILE_SIZE = 1_000_000

_LINK_REPARSE_TAGS: frozenset[int] = frozenset(
    {
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    }
)

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        ".next",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "target",
        "vendor",
    }
)


def _is_windows_platform() -> bool:
    """Return whether the current platform uses Windows path semantics."""
    return os.name == "nt"


def is_ignored_dir(
    name: str,
    ignored_dirs: Collection[str] = IGNORED_DIRS,
    *,
    case_insensitive: bool | None = None,
) -> bool:
    """Return True if directory name matches ignored_dirs.

    When case_insensitive is None, matching is case-insensitive on Windows
    (os.name == "nt") and case-sensitive on POSIX.
    """
    if case_insensitive is None:
        case_insensitive = _is_windows_platform()
    if not case_insensitive:
        return name in ignored_dirs
    folded = name.casefold()
    return any(entry.casefold() == folded for entry in ignored_dirs)


def _is_missing_path_error(exc: OSError) -> bool:
    """Return True when an OSError indicates a missing or non-directory path."""
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return True
    if exc.errno in (errno.ENOENT, errno.ENOTDIR):
        return True
    return getattr(exc, "winerror", None) in (2, 3, 267)


def is_symlink_or_junction(path: Path) -> bool:
    """Return True if path is a symbolic link, NTFS junction, or link reparse point.

    Inspects the directory entry itself without following its target. Missing
    paths return False; unexpected OSError values (such as PermissionError)
    propagate so callers fail closed.
    """
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and bool(is_junction()):
            return True
        stat_result = path.lstat()
    except OSError as exc:
        if _is_missing_path_error(exc):
            return False
        raise

    if stat.S_ISLNK(stat_result.st_mode):
        return True

    if _is_windows_platform():
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        file_attrs = getattr(stat_result, "st_file_attributes", 0)
        if file_attrs & reparse_attr:
            reparse_tag = getattr(stat_result, "st_reparse_tag", 0)
            return reparse_tag == 0 or reparse_tag in _LINK_REPARSE_TAGS

    return False


def is_within_root(path: Path, resolved_root: Path) -> bool:
    """Return True if path is not a link/junction and resolves within resolved_root.

    Checks the leaf entry with is_symlink_or_junction() before resolving so an
    untrusted link or junction target is not followed silently. Note: callers
    validating unwalked multi-component paths must still validate each ancestor
    component from resolved_root downward.
    """
    try:
        if is_symlink_or_junction(path):
            return False
        return path.resolve(strict=False).is_relative_to(resolved_root)
    except OSError:
        return False


def iter_repository_files(
    root: Path,
    *,
    ignored_dirs: Collection[str] = IGNORED_DIRS,
) -> Iterator[Path]:
    """Yield regular, non-symlinked files within root in deterministic sorted order."""
    resolved_root = root.resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        return

    def _on_walk_error(_error: OSError) -> None:
        return

    for dirpath, dirnames, filenames in os.walk(
        resolved_root,
        topdown=True,
        onerror=_on_walk_error,
        followlinks=False,
    ):
        current_dir = Path(dirpath)

        safe_dirnames: list[str] = []
        for dirname in sorted(dirnames):
            if is_ignored_dir(dirname, ignored_dirs):
                continue
            candidate_dir = current_dir / dirname
            if is_within_root(candidate_dir, resolved_root):
                safe_dirnames.append(dirname)
        dirnames[:] = safe_dirnames

        for filename in sorted(filenames):
            candidate_file = current_dir / filename
            try:
                if is_symlink_or_junction(candidate_file):
                    continue
                if not candidate_file.is_file():
                    continue
                if not candidate_file.resolve(strict=False).is_relative_to(resolved_root):
                    continue
            except OSError:
                continue
            yield candidate_file
