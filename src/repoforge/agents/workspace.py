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
from typing import TYPE_CHECKING, Any

from repoforge.intelligence.file_discovery import is_symlink_or_junction

if TYPE_CHECKING:
    from repoforge.agents.models import AgentResult


class WorkspaceError(RuntimeError):
    """Base error for workspace management failures."""


class InvalidRepositoryError(WorkspaceError):
    """The supplied path is not a usable Git repository."""


class InvalidPatchError(WorkspaceError):
    """A patch is malformed or attempts an unsafe workspace operation."""


class WorkspaceCleanupError(WorkspaceError):
    """A temporary workspace could not be removed."""


_MODE_LINE_RE = re.compile(r"^(?:new file |deleted file |old |new )mode\s+(\S+)\s*$")
_INDEX_MODE_RE = re.compile(r"^index\s+[0-9a-fA-F]+\.\.[0-9a-fA-F]+(?:\s+(\S+))?\s*$")
_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:\s.*)?$")
_BINARY_FILES_DIFFER_RE = re.compile(r"^Binary files .+ and .+ differ$")
_ALLOWED_FILE_MODES = frozenset({"100644", "100755"})
_C_ESCAPE_BYTES: dict[str, int] = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    "\\": ord("\\"),
    '"': ord('"'),
}
_GIT_TIMEOUT_SECONDS = 60
_HARDENED_GIT_CONFIG_ARGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "diff.external=",
    "-c",
    "submodule.recurse=false",
    "-c",
    f"core.attributesFile={os.devnull}",
    "-c",
    "core.pager=cat",
)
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
        "TMPDIR",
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
    environment["GIT_ATTR_NOSYSTEM"] = "1"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    if worktree is not None:
        resolved = str(worktree.resolve())
        environment["GIT_DIR"] = str(Path(resolved) / ".git")
        environment["GIT_WORK_TREE"] = resolved
        environment["GIT_INDEX_FILE"] = str(Path(resolved) / ".git" / "index")
    return environment


def _validate_git_metadata(workspace: Path, *, require_present: bool = True) -> Path | None:
    """Validate that workspace/.git is a real in-workspace directory (not symlink/gitdir)."""
    resolved_workspace = workspace.expanduser().resolve()
    git_entry = resolved_workspace / ".git"
    if is_symlink_or_junction(git_entry):
        raise InvalidRepositoryError("Workspace .git entry must not be a symlink or junction.")
    if git_entry.is_file():
        raise InvalidRepositoryError(
            "Workspace .git entry must be a directory, not a gitdir redirection or file."
        )
    if git_entry.exists():
        if not git_entry.is_dir():
            raise InvalidRepositoryError("Workspace .git entry is not a directory.")
        if not git_entry.resolve().is_relative_to(resolved_workspace):
            raise InvalidRepositoryError("Workspace .git metadata resolves outside the workspace.")
        config_file = git_entry / "config"
        if is_symlink_or_junction(config_file) or (
            config_file.exists() and not config_file.resolve().is_relative_to(resolved_workspace)
        ):
            raise InvalidRepositoryError("Workspace .git/config resolves outside the workspace.")
        return git_entry
    if require_present:
        raise InvalidRepositoryError("Workspace .git directory is missing.")
    return None


def _neutralize_git_filter_args(git_dir: Path | None) -> tuple[str, ...]:
    """Return -c overrides disabling any filter.<name>.* commands in git_dir/config."""
    if git_dir is None:
        return ()
    config_file = git_dir / "config"
    if not config_file.is_file():
        return ()
    result = subprocess.run(
        [
            "git",
            *_HARDENED_GIT_CONFIG_ARGS,
            "config",
            "--file",
            str(config_file),
            "--includes",
            "--name-only",
            "--get-regexp",
            r"^filter\.",
        ],
        env=_git_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode == 1:
        return ()
    if result.returncode != 0:
        raise WorkspaceError("Could not inspect repository Git filter configuration safely.")

    seen: set[str] = set()
    args: list[str] = []
    for line in result.stdout.splitlines():
        key = line.strip()
        prefix, _, _ = key.rpartition(".")
        if not prefix.lower().startswith("filter."):
            continue
        name = prefix[len("filter.") :]
        if not name or "\x00" in name or name in seen:
            continue
        seen.add(name)
        args.extend(
            [
                "-c",
                f"filter.{name}.clean=",
                "-c",
                f"filter.{name}.smudge=",
                "-c",
                f"filter.{name}.process=",
                "-c",
                f"filter.{name}.required=false",
            ]
        )
    return tuple(args)


def _run_git(
    args: list[str],
    *,
    cwd: Path | None = None,
    timeout: int | float = _GIT_TIMEOUT_SECONDS,
) -> str:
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
            ["git", *_HARDENED_GIT_CONFIG_ARGS, *args],
            cwd=cwd,
            env=_git_environment(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceError(f"Git operation timed out after {timeout}s") from exc
    except OSError as exc:
        raise WorkspaceError(f"Could not run Git: {exc}") from exc
    if result.returncode:
        raise WorkspaceError((result.stderr or result.stdout).strip() or "Git operation failed")
    return result.stdout.strip()


def _scan_quoted_token(text: str) -> tuple[str, str]:
    """Extract a leading double-quoted Git path token and the remaining string."""
    if not text.startswith('"'):
        raise InvalidPatchError(f"Expected quoted Git path token: {text!r}")
    idx = 1
    escaped = False
    while idx < len(text):
        char = text[idx]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            return text[: idx + 1], text[idx + 1 :]
        idx += 1
    raise InvalidPatchError(f"Unterminated quoted Git path: {text!r}")


def _unquote_git_path(token: str) -> str:
    """Decode a Git C-quoted path token into a UTF-8 string."""
    if not token.startswith('"'):
        return token
    if len(token) < 2 or not token.endswith('"'):
        raise InvalidPatchError(f"Malformed quoted Git path: {token!r}")
    buf = bytearray()
    inner = token[1:-1]
    idx = 0
    while idx < len(inner):
        char = inner[idx]
        if char != "\\":
            if char == '"':
                raise InvalidPatchError(f"Unescaped quote in Git path: {token!r}")
            buf.extend(char.encode("utf-8"))
            idx += 1
            continue
        idx += 1
        if idx >= len(inner):
            raise InvalidPatchError(f"Trailing escape in Git path: {token!r}")
        esc = inner[idx]
        if esc in _C_ESCAPE_BYTES:
            buf.append(_C_ESCAPE_BYTES[esc])
            idx += 1
        elif "0" <= esc <= "7":
            oct_digits = inner[idx : idx + 3]
            oct_len = 0
            for digit in oct_digits:
                if "0" <= digit <= "7":
                    oct_len += 1
                else:
                    break
            byte_val = int(inner[idx : idx + oct_len], 8)
            if byte_val > 0xFF:
                raise InvalidPatchError(f"Out-of-range octal escape in Git path: {token!r}")
            buf.append(byte_val)
            idx += oct_len
        else:
            raise InvalidPatchError(f"Unsupported escape sequence in Git path: {token!r}")
    try:
        return bytes(buf).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidPatchError(f"Non-UTF-8 patch path is not supported: {token!r}") from exc


def _strip_diff_prefix(raw: str, prefix: str) -> str:
    if not raw.startswith(prefix):
        raise InvalidPatchError(f"Expected {prefix!r} prefix in diff header: {raw!r}")
    return raw[len(prefix) :]


def _parse_diff_git_header(line: str) -> tuple[str, str]:
    """Parse 'diff --git <a_path> <b_path>' supporting C-quoted and spaced paths."""
    rest = line[len("diff --git ") :]
    if rest.startswith('"'):
        left_tok, remainder = _scan_quoted_token(rest)
        if not remainder.startswith(" "):
            raise InvalidPatchError(f"Malformed diff --git header: {line!r}")
        right_part = remainder[1:]
        if right_part.startswith('"'):
            right_tok, trailing = _scan_quoted_token(right_part)
            if trailing:
                raise InvalidPatchError(f"Unexpected trailing text in diff --git header: {line!r}")
        else:
            right_tok = right_part
        left = _strip_diff_prefix(_unquote_git_path(left_tok), "a/")
        right = _strip_diff_prefix(_unquote_git_path(right_tok), "b/")
        return left, right

    if ' "b/' in rest:
        split_idx = rest.find(' "b/')
        left_raw = rest[:split_idx]
        right_tok, trailing = _scan_quoted_token(rest[split_idx + 1 :])
        if trailing:
            raise InvalidPatchError(f"Unexpected trailing text in diff --git header: {line!r}")
        left = _strip_diff_prefix(left_raw, "a/")
        right = _strip_diff_prefix(_unquote_git_path(right_tok), "b/")
        return left, right

    if not rest.startswith("a/"):
        raise InvalidPatchError(f"Malformed diff --git header: {line!r}")
    # Handle unquoted paths with spaces safely: prefer an equal-path split
    # when multiple ' b/' occurrences exist.
    marker = " b/"
    candidates: list[tuple[str, str]] = []
    start = 0
    while True:
        pos = rest.find(marker, start)
        if pos == -1:
            break
        candidates.append((rest[2:pos], rest[pos + len(marker) :]))
        start = pos + 1
    if not candidates:
        raise InvalidPatchError(f"Malformed diff --git header: {line!r}")
    if len(candidates) == 1:
        return candidates[0]
    equal_matches = [pair for pair in candidates if pair[0] == pair[1]]
    if len(equal_matches) == 1:
        return equal_matches[0]
    raise InvalidPatchError(f"Ambiguous unquoted diff --git header: {line!r}")


def _parse_diff_file_header(line: str) -> str:
    """Parse '--- <path>' or '+++ <path>' supporting C-quoted paths and timestamps."""
    rest = line[4:]
    if rest.startswith('"'):
        tok, trailing = _scan_quoted_token(rest)
        if trailing and not trailing.startswith("\t"):
            raise InvalidPatchError(f"Malformed file header line: {line!r}")
        raw = _unquote_git_path(tok)
    else:
        raw = rest.split("\t", 1)[0]
    if raw == "/dev/null":
        return raw
    if not raw.startswith(("a/", "b/")):
        raise InvalidPatchError(f"Diff file header must use 'a/' or 'b/' prefix: {raw!r}")
    return raw[2:]


def _validate_patch_mode_line(line: str) -> None:
    """Reject symlink (120000), gitlink (160000), and unsupported file modes."""
    mode_match = _MODE_LINE_RE.match(line)
    mode: str | None = mode_match.group(1) if mode_match else None
    if mode is None:
        index_match = _INDEX_MODE_RE.match(line)
        if not index_match:
            return
        mode = index_match.group(1)
        if mode is None:
            return
    normalized = mode.lstrip("0") or "0"
    if normalized == "120000":
        raise InvalidPatchError("Symlink patches are not supported")
    if normalized == "160000":
        raise InvalidPatchError("Gitlink/submodule patches are not supported")
    if mode not in _ALLOWED_FILE_MODES:
        raise InvalidPatchError(f"Unsupported file mode in patch: {mode!r}")


def _parse_and_validate_patch(patch: str, root: Path) -> set[str]:
    """Parse a Git unified diff using a hunk-aware state machine and validate all paths."""
    if not patch.strip():
        raise InvalidPatchError("Patch is empty")

    validated_paths: set[str] = set()
    in_diff_git_section = False
    section_has_hunk = False
    saw_from_header = False
    saw_to_header = False
    old_remaining = 0
    new_remaining = 0
    saw_any_hunk = False

    def _validate_path(raw_path: str) -> None:
        checked = _safe_patch_path(raw_path, root)
        if checked is not None:
            validated_paths.add(raw_path)

    def _close_section_if_open() -> None:
        if saw_from_header and not saw_to_header:
            raise InvalidPatchError("Incomplete file header in patch: missing '+++ '")
        if in_diff_git_section and not section_has_hunk:
            raise InvalidPatchError("Unsupported metadata-only or empty diff section")

    for line in patch.splitlines():
        if old_remaining > 0 or new_remaining > 0:
            if line == r"\ No newline at end of file":
                continue
            if line.startswith(" "):
                old_remaining -= 1
                new_remaining -= 1
            elif line.startswith("-"):
                old_remaining -= 1
            elif line.startswith("+"):
                new_remaining -= 1
            else:
                raise InvalidPatchError(
                    f"Malformed hunk body or mismatched hunk line count near: {line!r}"
                )
            if old_remaining < 0 or new_remaining < 0:
                raise InvalidPatchError("Hunk body exceeds declared line count")
            continue

        if line == r"\ No newline at end of file":
            if not saw_any_hunk:
                raise InvalidPatchError("Unexpected no-newline marker outside hunk")
            continue

        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            raise InvalidPatchError("Git rename and copy patches are not supported")
        if line == "GIT binary patch" or _BINARY_FILES_DIFFER_RE.match(line):
            raise InvalidPatchError("Binary patches are not supported")

        if line.startswith("diff --git "):
            _close_section_if_open()
            in_diff_git_section = True
            section_has_hunk = False
            saw_from_header = False
            saw_to_header = False
            left, right = _parse_diff_git_header(line)
            _validate_path(left)
            _validate_path(right)
            continue

        if _MODE_LINE_RE.match(line) or _INDEX_MODE_RE.match(line):
            _validate_patch_mode_line(line)
            continue

        if line.startswith("--- "):
            if saw_from_header and not saw_to_header:
                raise InvalidPatchError("Duplicate '--- ' header without '+++ '")
            from_path = _parse_diff_file_header(line)
            _validate_path(from_path)
            saw_from_header = True
            saw_to_header = False
            continue

        if line.startswith("+++ "):
            if not saw_from_header or saw_to_header:
                raise InvalidPatchError("Unexpected '+++ ' header without preceding '--- '")
            to_path = _parse_diff_file_header(line)
            _validate_path(to_path)
            saw_to_header = True
            continue

        hunk_match = _HUNK_HEADER_RE.match(line)
        if hunk_match:
            if not (saw_from_header and saw_to_header):
                raise InvalidPatchError("Hunk header appears before '---'/'+++' file headers")
            old_remaining = int(hunk_match.group(2)) if hunk_match.group(2) is not None else 1
            new_remaining = int(hunk_match.group(4)) if hunk_match.group(4) is not None else 1
            section_has_hunk = True
            saw_any_hunk = True
            continue

        if line == "":
            if saw_from_header and not saw_to_header:
                raise InvalidPatchError("Unexpected blank line inside file header")
            continue

        raise InvalidPatchError(f"Unsupported or malformed patch line: {line!r}")

    if old_remaining > 0 or new_remaining > 0:
        raise InvalidPatchError("Truncated hunk in patch")
    _close_section_if_open()

    if not validated_paths or not saw_any_hunk:
        raise InvalidPatchError("Patch contains no supported unified-diff file headers")
    return validated_paths


def validate_captured_patch(patch: str, root: Path) -> None:
    """Validate a captured Git diff against unsupported changes and unsafe paths.

    Unlike _parse_and_validate_patch, this permits empty diffs and minimal
    diff --git header stubs used in unit mocks when no mode-only or unsupported
    sections are present.
    """
    if not patch.strip():
        return

    old_remaining = 0
    new_remaining = 0
    in_diff_section = False
    section_has_hunk = False
    section_has_mode_change = False

    def _close_section() -> None:
        if in_diff_section and section_has_mode_change and not section_has_hunk:
            raise InvalidPatchError("Mode-only patches are not supported")

    for line in patch.splitlines():
        if old_remaining > 0 or new_remaining > 0:
            if line == r"\ No newline at end of file":
                continue
            if line.startswith(" "):
                old_remaining -= 1
                new_remaining -= 1
            elif line.startswith("-"):
                old_remaining -= 1
            elif line.startswith("+"):
                new_remaining -= 1
            else:
                raise InvalidPatchError(f"Malformed hunk body near: {line!r}")
            if old_remaining < 0 or new_remaining < 0:
                raise InvalidPatchError("Hunk body exceeds declared line count")
            continue

        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            raise InvalidPatchError("Git rename and copy patches are not supported")
        if line == "GIT binary patch" or _BINARY_FILES_DIFFER_RE.match(line):
            raise InvalidPatchError("Binary patches are not supported")

        if line.startswith("diff --git "):
            _close_section()
            in_diff_section = True
            section_has_hunk = False
            section_has_mode_change = False
            left, right = _parse_diff_git_header(line)
            _safe_patch_path(left, root)
            _safe_patch_path(right, root)
            continue

        if _MODE_LINE_RE.match(line) or _INDEX_MODE_RE.match(line):
            _validate_patch_mode_line(line)
            if _MODE_LINE_RE.match(line):
                section_has_mode_change = True
            continue

        if line.startswith(("--- ", "+++ ")):
            path = _parse_diff_file_header(line)
            _safe_patch_path(path, root)
            continue

        hunk_match = _HUNK_HEADER_RE.match(line)
        if hunk_match:
            old_remaining = int(hunk_match.group(2)) if hunk_match.group(2) is not None else 1
            new_remaining = int(hunk_match.group(4)) if hunk_match.group(4) is not None else 1
            section_has_hunk = True

    if old_remaining > 0 or new_remaining > 0:
        raise InvalidPatchError("Truncated hunk in captured patch")
    _close_section()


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
            if is_symlink_or_junction(cursor):
                raise InvalidPatchError(f"Patch path uses a symlink or junction: {raw!r}")
            mode = cursor.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise InvalidPatchError(f"Patch path could not be validated safely: {raw!r}") from exc

        if stat.S_ISLNK(mode):
            raise InvalidPatchError(f"Patch path uses a symlink: {raw!r}")
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise InvalidPatchError(f"Patch path uses an unsupported file type: {raw!r}")
    resolved_candidate = candidate.resolve(strict=False)
    if not resolved_candidate.is_relative_to(root):
        raise InvalidPatchError(f"Patch path escapes workspace: {raw!r}")
    resolved_rel = resolved_candidate.relative_to(root)
    if resolved_rel.parts and resolved_rel.parts[0].casefold() == ".git":
        raise InvalidPatchError(f"Git metadata cannot be modified by a patch: {raw!r}")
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
        self.path = Path(self._temp_dir).resolve() / "workspace"
        self._apply_lock = Lock()
        self._cleaned = False
        try:
            _run_git(
                [
                    "clone",
                    "--quiet",
                    "--no-hardlinks",
                    "--",
                    str(self.repository_path),
                    str(self.path),
                ]
            )
            _run_git(["checkout", "--quiet", "--detach", self.baseline_commit], cwd=self.path)
        except Exception:
            try:
                self.cleanup()
            except WorkspaceCleanupError:
                pass
            raise

    def apply_patch(self, patch: str) -> None:
        """Validate paths and apply a unified diff inside this clone."""
        # Serialize validation and application for this manager instance. This
        # does not prevent a privileged external process from changing files.
        with self._apply_lock:
            self._apply_patch(patch)

    def apply_agent_result(self, result: AgentResult) -> None:
        """Replay an AgentResult.patch only when it is present and unredacted.

        Redacted patches are audit/reporting artifacts and cannot be safely
        replayed; callers must inspect the isolated workspace directly or fail
        explicitly.
        """
        if result.patch_redacted:
            raise InvalidPatchError(
                "Cannot replay a redacted AgentResult.patch; use the isolated workspace "
                "directly or an unredacted patch."
            )
        if result.patch is None:
            raise InvalidPatchError("AgentResult contains no patch to replay.")
        self.apply_patch(result.patch)

    def _apply_patch(self, patch: str) -> None:
        _parse_and_validate_patch(patch, self.path)
        try:
            patch_bytes = patch.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InvalidPatchError(f"Patch contains non-UTF-8 characters: {exc}") from exc

        try:
            filter_args = _neutralize_git_filter_args(_validate_git_metadata(self.path))
            base_cmd = [
                "git",
                *_HARDENED_GIT_CONFIG_ARGS,
                *filter_args,
                "apply",
            ]
            env = _git_environment(self.path)
            check_result = subprocess.run(
                [*base_cmd, "--check", "--unidiff-zero", "--whitespace=nowarn", "-"],
                cwd=self.path,
                env=env,
                input=patch_bytes,
                capture_output=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                check=False,
            )
            if check_result.returncode:
                detail = (
                    (check_result.stderr or check_result.stdout)
                    .decode("utf-8", errors="replace")
                    .strip()
                )
                raise InvalidPatchError(detail or "Patch rejected")

            result = subprocess.run(
                [*base_cmd, "--unidiff-zero", "--whitespace=nowarn", "-"],
                cwd=self.path,
                env=env,
                input=patch_bytes,
                capture_output=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise InvalidPatchError(
                f"Patch application timed out after {_GIT_TIMEOUT_SECONDS}s"
            ) from exc
        except (OSError, WorkspaceError) as exc:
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

            def _unlink_link_entry(link_path: Path) -> None:
                try:
                    os.rmdir(link_path)
                except FileNotFoundError:
                    return
                except OSError:
                    try:
                        os.unlink(link_path)
                    except FileNotFoundError:
                        return

            def _unlink_reparse_points(directory: Path) -> None:
                try:
                    if is_symlink_or_junction(directory):
                        _unlink_link_entry(directory)
                        return
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            entry_path = Path(entry.path)
                            if is_symlink_or_junction(entry_path):
                                _unlink_link_entry(entry_path)
                            elif entry.is_dir(follow_symlinks=False):
                                _unlink_reparse_points(entry_path)
                except FileNotFoundError:
                    return

            def _retry_readonly(
                func: Callable[[str], Any],
                path: str,
                exc: BaseException,
            ) -> None:
                if not isinstance(exc, OSError):
                    raise exc
                target = Path(path)
                if is_symlink_or_junction(target):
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
                _unlink_reparse_points(temp_root)
                shutil.rmtree(self._temp_dir, **rmtree_kwargs)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise WorkspaceCleanupError(
                    f"Could not clean workspace {self.path}: {exc}"
                ) from exc
            self._cleaned = True

    def __enter__(self) -> RepositoryWorkspace:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.cleanup()
