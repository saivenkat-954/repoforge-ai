"""Codex CLI adapter for isolated repository workspaces."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from repoforge.agents.adapter import AgentAdapter
from repoforge.agents.models import AgentExecutionStatus, AgentInput, AgentResult
from repoforge.agents.workspace import (
    _HARDENED_GIT_CONFIG_ARGS,
    WorkspaceError,
    _git_environment,
    _neutralize_git_filter_args,
    _validate_git_metadata,
    validate_captured_patch,
)
from repoforge.intelligence.file_discovery import is_symlink_or_junction

_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])((?:--?)?(?:[A-Za-z0-9]+[_-])*"
    r"(?:api[_-]?key|api[_-]?secret|access[_-]?token|refresh[_-]?token|auth[_-]?token|"
    r"client[_-]?secret|token[_-]?secret|secret[_-]?access[_-]?key|secret[_-]?key|"
    r"password|passwd|authorization|token|secret))"
    r"([\"']?\s*[:=]\s*[\"']?|\s+(?=(?:Bearer|Basic|Token)\s+))"
    r"(?:(?:Bearer|Basic|Token)\s+)?([^\"'\s,;}]+)"
)
_BASELINE_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_GIT_TIMEOUT_SECONDS: float = 30.0
_STOP_TIMEOUT_SECONDS: float = 5.0
_COLLECT_TIMEOUT_SECONDS: float = 5.0
_GIT_REDIRECT_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


def _redact(text: str) -> str:
    return _SECRET_RE.sub(r"\1\2[REDACTED]", text)


def _agent_environment() -> dict[str, str]:
    """Keep normal Codex auth while preventing ambient Git redirection."""
    environment = os.environ.copy()
    for key in _GIT_REDIRECT_VARS:
        environment.pop(key, None)
    return environment


def _isolated_process_kwargs() -> dict[str, Any]:
    """Return platform kwargs that isolate a child process in its own process group."""
    if sys.platform == "win32":
        flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", None)
        if flag is not None:
            return {"creationflags": flag}
        return {}
    return {"start_new_session": True}


def build_prompt(agent_input: AgentInput) -> str:
    """Render the task as a concise, provider-independent instruction."""
    task = agent_input.task
    requirements = "\n".join(f"- {item}" for item in task.requirements)
    files = "\n".join(f"- {item}" for item in task.relevant_files)
    criteria = "\n".join(f"- {item.description}" for item in task.acceptance_criteria)
    scenarios = "\n".join(f"- {item}" for item in task.test_scenarios)
    return (
        f"Task: {task.title}\n\n{task.description}\n\nRequirements:\n{requirements}\n\n"
        f"Relevant files:\n{files}\n\nAcceptance criteria:\n{criteria}\n\n"
        f"Test scenarios:\n{scenarios}\n\nMake the requested changes in this workspace."
    )


class CodexAdapter(AgentAdapter):
    """Run Codex in workspace-write mode inside the supplied clone."""

    def __init__(self, executable: str = "codex", timeout_seconds: float = 900) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    async def run(self, agent_input: AgentInput) -> AgentResult:
        started = time.monotonic()
        workspace = agent_input.workspace_path.expanduser().resolve()
        try:
            if workspace.is_dir():
                _validate_git_metadata(workspace, require_present=False)
        except WorkspaceError as exc:
            return AgentResult(
                status=AgentExecutionStatus.FAILED,
                error_message=str(exc),
                error_type="InvalidWorkspace",
                duration_seconds=time.monotonic() - started,
            )
        if not workspace.is_dir() or await self._git_root(workspace) != workspace:
            return AgentResult(
                status=AgentExecutionStatus.FAILED,
                error_message="The supplied agent workspace is not a Git working tree root.",
                error_type="InvalidWorkspace",
                duration_seconds=time.monotonic() - started,
            )

        baseline_commit = agent_input.baseline_commit
        if baseline_commit is not None and not await self._is_valid_baseline_commit(
            workspace, baseline_commit
        ):
            return AgentResult(
                status=AgentExecutionStatus.FAILED,
                error_message=(
                    "The supplied baseline commit is invalid or unavailable in the workspace."
                ),
                error_type="InvalidBaseline",
                duration_seconds=time.monotonic() - started,
            )

        temp_dir = tempfile.mkdtemp(prefix="repoforge-codex-")
        try:
            message_path = Path(temp_dir) / "last-message.txt"
            command = [
                self.executable,
                "exec",
                "--cd",
                str(workspace),
                "--sandbox",
                "workspace-write",
                "--json",
                "--ephemeral",
                "--output-last-message",
                str(message_path),
                build_prompt(agent_input),
            ]
            process_kwargs: dict[str, Any] = {
                "cwd": workspace,
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
                "env": _agent_environment(),
                **_isolated_process_kwargs(),
            }

            process: asyncio.subprocess.Process | None = None
            communication: asyncio.Task[tuple[bytes, bytes]] | None = None
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    **process_kwargs,
                )
                communication = asyncio.create_task(process.communicate())
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    asyncio.shield(communication), timeout=self.timeout_seconds
                )
            except FileNotFoundError:
                return self._failure(
                    "Codex executable was not found.", "ExecutableNotFound", started
                )
            except TimeoutError:
                await self._stop(process)
                stdout_bytes, stderr_bytes = await self._collect(communication)
                stdout = _redact(stdout_bytes.decode("utf-8", errors="replace"))
                stderr = _redact(stderr_bytes.decode("utf-8", errors="replace"))
                patch, diff_error = await self._safe_git_diff(
                    workspace, baseline_commit=baseline_commit
                )
                redacted_patch = _redact(patch) if patch is not None else None
                patch_redacted = patch is not None and redacted_patch != patch
                error_message = "Codex execution exceeded its configured timeout."
                if diff_error:
                    error_message = f"{error_message} Patch capture failed: {diff_error}"
                return AgentResult(
                    status=AgentExecutionStatus.TIMED_OUT,
                    stdout=stdout,
                    stderr=stderr,
                    patch=redacted_patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=time.monotonic() - started,
                    error_message=error_message,
                    error_type="TimeoutError",
                )
            except asyncio.CancelledError:
                await self._stop(process)
                stdout_bytes, stderr_bytes = await self._collect(communication)
                stdout = _redact(stdout_bytes.decode("utf-8", errors="replace"))
                stderr = _redact(stderr_bytes.decode("utf-8", errors="replace"))
                patch, diff_error = await self._safe_git_diff(
                    workspace, baseline_commit=baseline_commit
                )
                redacted_patch = _redact(patch) if patch is not None else None
                patch_redacted = patch is not None and redacted_patch != patch
                error_message = "Codex execution was cancelled."
                if diff_error:
                    error_message = f"{error_message} Patch capture failed: {diff_error}"
                return AgentResult(
                    status=AgentExecutionStatus.CANCELLED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=redacted_patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=time.monotonic() - started,
                    error_message=error_message,
                    error_type="CancelledError",
                )
            except OSError:
                return self._failure("Codex could not be started.", "ProcessError", started)

            stdout = _redact(stdout_bytes.decode("utf-8", errors="replace"))
            stderr = _redact(stderr_bytes.decode("utf-8", errors="replace"))
            try:
                patch_result, diff_error = await self._git_diff(
                    workspace, baseline_commit=baseline_commit
                )
            except asyncio.CancelledError:
                return AgentResult(
                    status=AgentExecutionStatus.CANCELLED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=None,
                    duration_seconds=time.monotonic() - started,
                    error_message="Codex execution was cancelled during patch capture.",
                    error_type="CancelledError",
                )
            duration = time.monotonic() - started
            if diff_error is not None or patch_result is None:
                detail = diff_error or "Unknown Git diff error."
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=None,
                    duration_seconds=duration,
                    error_message=(
                        f"Failed to capture workspace diff against baseline commit: {detail}"
                    ),
                    error_type="PatchCaptureError",
                )
            patch = _redact(patch_result)
            patch_redacted = patch != patch_result

            if process.returncode != 0:
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=duration,
                    error_message="Codex exited with a non-zero status.",
                    error_type="ProcessError",
                )

            lines = [line.strip() for line in stdout.splitlines()]
            non_empty_lines = [line for line in lines if line]
            if not non_empty_lines:
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=duration,
                    error_message="Codex returned malformed JSONL output.",
                    error_type="MalformedOutput",
                )

            events: list[dict[str, object]] = []
            try:
                for line in non_empty_lines:
                    event = json.loads(line)
                    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                        raise ValueError("invalid event object")
                    events.append(event)
            except (json.JSONDecodeError, ValueError):
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=duration,
                    error_message="Codex returned malformed JSONL output.",
                    error_type="MalformedOutput",
                )

            if not any(event.get("type") == "turn.completed" for event in events):
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=duration,
                    error_message="Codex output did not include a completed turn event.",
                    error_type="IncompleteOutput",
                )

            temp_root = Path(temp_dir)
            if is_symlink_or_junction(temp_root) or is_symlink_or_junction(message_path):
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    patch_redacted=patch_redacted,
                    duration_seconds=duration,
                    error_message=(
                        "Codex temporary output path was redirected via link or junction."
                    ),
                    error_type="UnsafeTempFileError",
                )

            last_message = (
                message_path.read_text(encoding="utf-8", errors="replace")
                if message_path.exists()
                else ""
            )
            if last_message:
                stdout = (stdout + "\n" + _redact(last_message)).strip()
            return AgentResult(
                status=AgentExecutionStatus.SUCCEEDED,
                stdout=stdout,
                stderr=stderr,
                patch=patch,
                patch_redacted=patch_redacted,
                duration_seconds=duration,
            )
        finally:
            try:
                temp_root = Path(temp_dir)
                if is_symlink_or_junction(temp_root):
                    try:
                        os.rmdir(temp_root)
                    except OSError:
                        os.unlink(temp_root)
                else:
                    shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass

    @staticmethod
    async def _stop(
        process: asyncio.subprocess.Process | None,
        *,
        timeout: float = _STOP_TIMEOUT_SECONDS,
        isolated_group: bool = True,
    ) -> None:
        if process is None or process.returncode is not None:
            return
        pid = getattr(process, "pid", None)
        if (
            isinstance(pid, int)
            and not isinstance(pid, bool)
            and pid > 0
            and isolated_group
            and pid != os.getpid()
        ):
            if sys.platform == "win32":
                break_event = getattr(signal, "CTRL_BREAK_EVENT", None)
                if break_event is not None:
                    try:
                        os.kill(pid, break_event)
                    except (ProcessLookupError, PermissionError, OSError):
                        pass
            else:
                try:
                    pgid = os.getpgid(pid)
                    if pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
        try:
            process.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=timeout)
        except (TimeoutError, OSError, asyncio.CancelledError):
            pass

    @staticmethod
    async def _collect(
        communication: asyncio.Task[tuple[bytes, bytes]] | None,
        *,
        timeout: float = _COLLECT_TIMEOUT_SECONDS,
    ) -> tuple[bytes, bytes]:
        if communication is None:
            return b"", b""
        try:
            return await asyncio.wait_for(asyncio.shield(communication), timeout=timeout)
        except (TimeoutError, OSError, asyncio.CancelledError):
            communication.cancel()
            return b"", b""

    @staticmethod
    async def _git_root(workspace: Path) -> Path | None:
        try:
            stdout, _, returncode = await CodexAdapter._git_command(
                ["rev-parse", "--show-toplevel"], workspace
            )
            if returncode == 0:
                return Path(stdout.decode("utf-8", errors="replace").strip()).resolve()
        except (OSError, TimeoutError, WorkspaceError):
            pass
        return None

    @staticmethod
    async def _is_valid_baseline_commit(workspace: Path, baseline_commit: str) -> bool:
        if not _BASELINE_COMMIT_RE.fullmatch(baseline_commit):
            return False
        try:
            _, _, returncode = await CodexAdapter._git_command(
                ["rev-parse", "--verify", "--quiet", f"{baseline_commit}^{{commit}}"],
                workspace,
            )
            return returncode == 0
        except (OSError, TimeoutError, WorkspaceError):
            return False

    @staticmethod
    def _format_git_error(stderr_bytes: bytes, fallback: str) -> str:
        decoded = _redact(stderr_bytes.decode("utf-8", errors="replace").strip())
        if not decoded:
            return fallback
        if len(decoded) > 400:
            return decoded[:400].rstrip() + "..."
        return decoded

    @staticmethod
    async def _safe_git_diff(
        workspace: Path, *, baseline_commit: str | None = None
    ) -> tuple[str | None, str | None]:
        try:
            return await CodexAdapter._git_diff(workspace, baseline_commit=baseline_commit)
        except asyncio.CancelledError:
            return None, "Patch capture was cancelled."
        except TimeoutError as exc:
            return None, str(exc)

    @staticmethod
    async def _git_diff(
        workspace: Path, *, baseline_commit: str | None = None
    ) -> tuple[str | None, str | None]:
        chunks: list[bytes] = []
        diff_target = baseline_commit or "HEAD"
        try:
            git_dir = _validate_git_metadata(workspace, require_present=False)
            filter_args = _neutralize_git_filter_args(git_dir)
            stdout, stderr, returncode = await CodexAdapter._git_command(
                [
                    *filter_args,
                    "-c",
                    "core.quotePath=false",
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    diff_target,
                    "--",
                ],
                workspace,
            )
            if returncode != 0:
                return None, CodexAdapter._format_git_error(
                    stderr, f"git diff exited with code {returncode}."
                )
            chunks.append(stdout)
            untracked, untracked_err, returncode = await CodexAdapter._git_command(
                [*filter_args, "ls-files", "--others", "--exclude-standard", "-z"], workspace
            )
            if returncode != 0:
                return None, CodexAdapter._format_git_error(
                    untracked_err, f"git ls-files exited with code {returncode}."
                )
            for raw_path in untracked.split(b"\0"):
                if not raw_path:
                    continue
                try:
                    path = raw_path.decode("utf-8")
                except UnicodeDecodeError:
                    return (
                        None,
                        "Workspace contains a non-UTF-8 untracked filename that cannot be "
                        "safely captured.",
                    )
                new_file_diff, no_index_err, diff_code = await CodexAdapter._git_command(
                    [
                        *filter_args,
                        "-c",
                        "core.quotePath=false",
                        "diff",
                        "--no-index",
                        "--no-ext-diff",
                        "--no-textconv",
                        "--",
                        "/dev/null",
                        path,
                    ],
                    workspace,
                )
                if diff_code not in (0, 1):
                    return None, CodexAdapter._format_git_error(
                        no_index_err,
                        f"git diff --no-index failed for {path!r} (code {diff_code}).",
                    )
                chunks.append(new_file_diff)
            try:
                patch_text = b"".join(chunks).decode("utf-8")
            except UnicodeDecodeError:
                return (
                    None,
                    "Captured workspace diff contains non-UTF-8 bytes and cannot be "
                    "represented as a UTF-8 patch.",
                )
            validate_captured_patch(patch_text, workspace.expanduser().resolve())
            return patch_text, None
        except subprocess.TimeoutExpired as exc:
            return None, f"Git config inspection timed out after {exc.timeout}s."
        except TimeoutError as exc:
            return None, str(exc)
        except (OSError, WorkspaceError) as exc:
            return None, str(exc) or type(exc).__name__

    @staticmethod
    async def _git_command(
        args: list[str],
        workspace: Path,
        *,
        timeout: float = _GIT_TIMEOUT_SECONDS,
    ) -> tuple[bytes, bytes, int]:
        git_dir = _validate_git_metadata(workspace, require_present=False)
        git_env = _git_environment(workspace if git_dir is not None else None)
        process = await asyncio.create_subprocess_exec(
            "git",
            *_HARDENED_GIT_CONFIG_ARGS,
            *args,
            cwd=workspace,
            env=git_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **_isolated_process_kwargs(),
        )
        communication = asyncio.create_task(process.communicate())
        try:
            stdout, stderr = await asyncio.wait_for(asyncio.shield(communication), timeout=timeout)
        except TimeoutError as exc:
            await CodexAdapter._stop(process)
            await CodexAdapter._collect(communication)
            raise TimeoutError(
                f"Git command timed out after {timeout} seconds: git {' '.join(args)}"
            ) from exc
        except asyncio.CancelledError:
            await CodexAdapter._stop(process)
            await CodexAdapter._collect(communication)
            raise
        return stdout, stderr, process.returncode if process.returncode is not None else -1

    @staticmethod
    def _failure(message: str, error_type: str, started: float) -> AgentResult:
        return AgentResult(
            status=AgentExecutionStatus.FAILED,
            duration_seconds=time.monotonic() - started,
            error_message=message,
            error_type=error_type,
        )
