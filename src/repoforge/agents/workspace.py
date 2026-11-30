"""Temporary, isolated Git workspaces for untrusted agent patches."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Any


class WorkspaceError(RuntimeError):
    """Base error for workspace management failures."""


class InvalidRepositoryError(WorkspaceError):
    """The supplied path is not a usable Git repository."""


class InvalidPatchError(WorkspaceError):
    """A patch is malformed or attempts an unsafe workspace operation."""


class WorkspaceCleanupError(WorkspaceError):
    """A temporary workspace could not be removed."""


_HEADER_RE = re.compile(r"^(---|\+\+\+) (.+?)(?:\t.*)?$")
_GIT_PATH_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")
_WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    "conin$",
    "conout$",
    *(f"com{digit}" for digit in "123456789¹²³"),
    *(f"lpt{digit}" for digit in "123456789¹²³"),
}
_WINDOWS_INVALID_PATH_CHARS = frozenset('<>:"|?*')


def _git_environment(worktree: Path | None = None) -> dict[str, str]:
    """Build a minimal Git environment, optionally binding Git to one worktree."""
    preserved = (
        "PATH",
        "SystemRoot",
        "WINDIR",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
    )
    environment = {key: value for key in preserved if (value := os.environ.get(key)) is not None}
    # Ignore ambient/system configuration without changing any user's config.
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    environment["GIT_CONFIG_GLOBAL"] = os.devnull
    if worktree is not None:
        resolved = str(worktree.resolve())
        environment["GIT_DIR"] = str(Path(resolved) / ".git")
        environment["GIT_WORK_TREE"] = resolved
        environment["GIT_INDEX_FILE"] = str(Path(resolved) / ".git" / "index")
    return environment


def _run_git(args: list[str], *, cwd: Path | None = None) -> str:
    if not isinstance(args, list) or not args:
        raise WorkspaceError("Git arguments must be a non-empty list of strings.")
    for arg in args:
        if not isinstance(arg, str) or "\x00" in arg:
            raise WorkspaceError(f"Invalid Git argument: {arg!r}")
    if cwd is not None:
        if not isinstance(cwd, Path) or "\x00" in str(cwd):
            raise WorkspaceError(f"Invalid Git working directory: {cwd!r}")

    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=_git_environment(),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise WorkspaceError(f"Could not run Git: {exc}") from exc
    if result.returncode:
        raise WorkspaceError((result.stderr or result.stdout).strip() or "Git operation failed")
    return result.stdout.strip()


def _safe_patch_path(raw: str, root: Path) -> Path | None:
    if raw == "/dev/null":
        return None
    if raw.startswith('"') or "\\" in raw:
        raise InvalidPatchError(f"Unsupported or unsafe patch path: {raw!r}")
    path = PurePosixPath(raw)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise InvalidPatchError(f"Patch path must stay inside workspace: {raw!r}")
    # Validate the original components before constructing a filesystem path.
    # Windows aliases trailing dots/spaces and reserves device names even when
    # they have extensions, so accepting these spellings would be ambiguous.
    raw_parts = raw.split("/")
    if len(raw_parts) != len(path.parts) or any(part in ("", ".", "..") for part in raw_parts):
        raise InvalidPatchError(f"Ambiguous patch path: {raw!r}")
    for part in raw_parts:
        if part.endswith((" ", ".")) or any(
            ord(char) < 32 or char in _WINDOWS_INVALID_PATH_CHARS for char in part
        ):
            raise InvalidPatchError(f"Ambiguous or unsafe Windows patch path: {raw!r}")
        device_stem = part.split(".", 1)[0].rstrip(" .").casefold()
        if device_stem in _WINDOWS_RESERVED_NAMES:
            raise InvalidPatchError(f"Reserved Windows device path: {raw!r}")
    if path.parts[0].casefold() == ".git":
        raise InvalidPatchError(f"Git metadata cannot be modified by a patch: {raw!r}")
    candidate = root.joinpath(*path.parts)
    cursor = root
    for part in path.parts:
        cursor = cursor / part
        try:
            mode = cursor.lstat().st_mode
        except FileNotFoundError:
            continue

        if stat.S_ISLNK(mode):
            raise InvalidPatchError(f"Patch path uses a symlink: {raw!r}")
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise InvalidPatchError(f"Patch path uses an unsupported file type: {raw!r}")
    if not candidate.resolve(strict=False).is_relative_to(root):
        raise InvalidPatchError(f"Patch path escapes workspace: {raw!r}")
    return candidate


class RepositoryWorkspace:
    """A private temporary clone for validated patches.

    Per-instance patch applications are serialized. A sufficiently privileged
    local process can still interfere with filesystem operations concurrently.
    """

    def __init__(self, repository_path: Path | str) -> None:
        source = Path(repository_path).expanduser().resolve()
        if not source.is_dir():
            raise InvalidRepositoryError(f"Repository directory does not exist: {source}")
        try:
            baseline = _run_git(["rev-parse", "--show-toplevel"], cwd=source)
            self.baseline_commit = _run_git(["rev-parse", "HEAD"], cwd=source)
        except WorkspaceError as exc:
            raise InvalidRepositoryError(f"Invalid Git repository {source}: {exc}") from exc
        self.repository_path = Path(baseline).resolve()
        self._temp_dir = tempfile.mkdtemp(prefix="repoforge_agent_")
        self.path = Path(self._temp_dir) / "workspace"
        self._apply_lock = Lock()
        try:
            _run_git(
                ["clone", "--quiet", "--no-hardlinks", str(self.repository_path), str(self.path)]
            )
            _run_git(["checkout", "--quiet", "--detach", self.baseline_commit], cwd=self.path)
        except Exception:
            self.cleanup()
            raise
        self._cleaned = False

    def apply_patch(self, patch: str) -> None:
        """Validate paths and apply a unified diff inside this clone."""
        # Serialize validation and application for this manager instance. This
        # does not prevent a privileged external process from changing files.
        with self._apply_lock:
            self._apply_patch(patch)

    def _apply_patch(self, patch: str) -> None:
        if not patch.strip():
            raise InvalidPatchError("Patch is empty")
        paths: set[str] = set()
        for line in patch.splitlines():
            if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
                raise InvalidPatchError("Git rename and copy patches are not supported")
            git_match = _GIT_PATH_RE.match(line)
            if git_match:
                paths.update(
                    raw[2:] if raw.startswith(("a/", "b/")) else raw for raw in git_match.groups()
                )
            header_match = _HEADER_RE.match(line)
            if header_match:
                raw = header_match.group(2).split("\t", 1)[0]
                path = raw[2:] if raw.startswith(("a/", "b/")) else raw
                if path != "/dev/null":
                    paths.add(path)
            if "new file mode 120000" in line or "old mode 120000" in line:
                raise InvalidPatchError("Symlink patches are not supported")
        if not paths:
            raise InvalidPatchError("Patch contains no supported unified-diff file headers")
        for raw in paths:
            _safe_patch_path(raw, self.path)
        try:
            result = subprocess.run(
                ["git", "apply", "--unidiff-zero", "--whitespace=nowarn", "-"],
                cwd=self.path,
                env=_git_environment(self.path),
                input=patch.encode("utf-8"),
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise InvalidPatchError(f"Could not apply patch: {exc}") from exc
        if result.returncode:
            detail = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            raise InvalidPatchError(detail or "Patch rejected")

    def cleanup(self) -> None:
        """Remove the temporary clone, raising a clear error if removal fails."""
        with self._apply_lock:
            if getattr(self, "_cleaned", False):
                return
            temp_root = Path(self._temp_dir).resolve()

            def _retry_readonly(
                func: Callable[[str], Any],
                path: str,
                exc: BaseException,
            ) -> None:
                if not isinstance(exc, OSError):
                    raise exc
                target = Path(path)
                if target.is_symlink():
                    raise exc
                resolved = target.resolve(strict=False)
                if not resolved.is_relative_to(temp_root):
                    raise exc
                os.chmod(target, target.stat().st_mode | stat.S_IWRITE)
                func(path)

            rmtree_kwargs: dict[str, Any]
            if sys.version_info >= (3, 12):
                rmtree_kwargs = {"onexc": _retry_readonly}
            else:

                def _onerror(
                    func: Callable[[str], Any],
                    path: str,
                    exc_info: tuple[type[BaseException], BaseException, Any],
                ) -> None:
                    _retry_readonly(func, path, exc_info[1])

                rmtree_kwargs = {"onerror": _onerror}

            try:
                shutil.rmtree(self._temp_dir, **rmtree_kwargs)
            except OSError as exc:
                raise WorkspaceCleanupError(
                    f"Could not clean workspace {self.path}: {exc}"
                ) from exc
            self._cleaned = True

    def __enter__(self) -> RepositoryWorkspace:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.cleanup()
