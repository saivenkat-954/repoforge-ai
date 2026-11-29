"""Codex CLI adapter for isolated repository workspaces."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path

from repoforge.agents.adapter import AgentAdapter
from repoforge.agents.models import AgentExecutionStatus, AgentInput, AgentResult

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|password|authorization)"
    r"([\"']?\s*[:=]\s*[\"']?|\s+)(?:Bearer\s+)?([^\"'\s,;}]+)"
)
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
        if not workspace.is_dir() or await self._git_root(workspace) != workspace:
            return AgentResult(
                status=AgentExecutionStatus.FAILED,
                error_message="The supplied agent workspace is not a Git working tree root.",
                error_type="InvalidWorkspace",
                duration_seconds=time.monotonic() - started,
            )

        with tempfile.TemporaryDirectory(prefix="repoforge-codex-") as temp_dir:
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
            process: asyncio.subprocess.Process | None = None
            communication: asyncio.Task[tuple[bytes, bytes]] | None = None
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=workspace,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=_agent_environment(),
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
                patch = _redact(await self._git_diff(workspace))
                return AgentResult(
                    status=AgentExecutionStatus.TIMED_OUT,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    duration_seconds=time.monotonic() - started,
                    error_message="Codex execution exceeded its configured timeout.",
                    error_type="TimeoutError",
                )
            except asyncio.CancelledError:
                await self._stop(process)
                stdout_bytes, stderr_bytes = await self._collect(communication)
                stdout = _redact(stdout_bytes.decode("utf-8", errors="replace"))
                stderr = _redact(stderr_bytes.decode("utf-8", errors="replace"))
                patch = _redact(await self._git_diff(workspace))
                return AgentResult(
                    status=AgentExecutionStatus.CANCELLED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    duration_seconds=time.monotonic() - started,
                    error_message="Codex execution was cancelled.",
                    error_type="CancelledError",
                )
            except OSError:
                return self._failure("Codex could not be started.", "ProcessError", started)

            stdout = _redact(stdout_bytes.decode("utf-8", errors="replace"))
            stderr = _redact(stderr_bytes.decode("utf-8", errors="replace"))
            patch_result = await self._git_diff(workspace)
            patch = _redact(patch_result)
            duration = time.monotonic() - started
            try:
                lines = stdout.splitlines()
                if not lines:
                    raise json.JSONDecodeError("empty JSONL", stdout, 0)
                events: list[dict[str, object]] = []
                for line in lines:
                    event = json.loads(line)
                    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                        raise json.JSONDecodeError("invalid event object", line, 0)
                    events.append(event)
            except json.JSONDecodeError:
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    duration_seconds=duration,
                    error_message="Codex returned malformed JSONL output.",
                    error_type="MalformedOutput",
                )
            if process.returncode != 0:
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    duration_seconds=duration,
                    error_message="Codex exited with a non-zero status.",
                    error_type="ProcessError",
                )
            if not any(event.get("type") == "turn.completed" for event in events):
                return AgentResult(
                    status=AgentExecutionStatus.FAILED,
                    stdout=stdout,
                    stderr=stderr,
                    patch=patch,
                    duration_seconds=duration,
                    error_message="Codex output did not include a completed turn event.",
                    error_type="IncompleteOutput",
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
                duration_seconds=duration,
            )

    @staticmethod
    async def _stop(process: asyncio.subprocess.Process | None) -> None:
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()

    @staticmethod
    async def _collect(
        communication: asyncio.Task[tuple[bytes, bytes]] | None,
    ) -> tuple[bytes, bytes]:
        if communication is None:
            return b"", b""
        try:
            return await communication
        except (OSError, asyncio.CancelledError):
            return b"", b""

    @staticmethod
    async def _git_root(workspace: Path) -> Path | None:
        try:
            stdout, _, returncode = await CodexAdapter._git_command(
                ["rev-parse", "--show-toplevel"], workspace
            )
            if returncode == 0:
                return Path(stdout.decode("utf-8", errors="replace").strip()).resolve()
        except OSError:
            pass
        return None

    @staticmethod
    async def _git_diff(workspace: Path) -> str:
        chunks: list[bytes] = []
        try:
            stdout, _, returncode = await CodexAdapter._git_command(
                ["diff", "--no-ext-diff", "--find-renames", "--binary", "HEAD", "--"],
                workspace,
            )
            if returncode != 0:
                return ""
            chunks.append(stdout)
            untracked, _, returncode = await CodexAdapter._git_command(
                ["ls-files", "--others", "--exclude-standard", "-z"], workspace
            )
            if returncode != 0:
                return stdout.decode("utf-8", errors="replace")
            for raw_path in untracked.split(b"\0"):
                if not raw_path:
                    continue
                path = os.fsdecode(raw_path)
                new_file_diff, _, diff_code = await CodexAdapter._git_command(
                    ["diff", "--no-index", "--no-ext-diff", "--binary", "--", "/dev/null", path],
                    workspace,
                )
                if diff_code in (0, 1):
                    chunks.append(new_file_diff)
            return b"".join(chunks).decode("utf-8", errors="replace")
        except OSError:
            return ""

    @staticmethod
    async def _git_command(args: list[str], workspace: Path) -> tuple[bytes, bytes, int]:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=workspace,
            env=_agent_environment(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await process.communicate()
        except asyncio.CancelledError:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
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
