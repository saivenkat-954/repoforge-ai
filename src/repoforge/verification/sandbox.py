"""Isolated sandbox abstraction and Docker execution provider."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath
from uuid import uuid4

from repoforge.verification.command_policy import validate_command
from repoforge.verification.models import CommandSpec, ExecutionResult, StageStatus

MAX_OUTPUT_CHARS = 16_000

_SKIP_COPY_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

_MISSING_DEP_PATTERNS = (
    "no module named",
    "cannot find module",
    "could not resolve dependencies",
    "repository is offline",
    "missing go.sum entry",
    "executable file not found",
)

_SECRET_REDACTION_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_.-]{8,}['\"]?"
)


def _truncate_and_sanitize(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    sanitized = _SECRET_REDACTION_RE.sub(r"\1=[REDACTED]", text)
    if len(sanitized) <= limit:
        return sanitized, False
    return sanitized[:limit] + "\n...[truncated]", True


def _copy_repo_safely(source_root: Path, dest_root: Path) -> None:
    """Copy repository into an isolated workspace while blocking symlink escapes."""
    resolved_root = source_root.resolve()

    for current_dir, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current_path = Path(current_dir)
        rel_dir = current_path.relative_to(resolved_root)

        kept_dirs: list[str] = []
        for dirname in dirnames:
            if dirname in _SKIP_COPY_DIRS:
                continue
            candidate_dir = current_path / dirname
            if candidate_dir.is_symlink():
                target = candidate_dir.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(f"Symlink escapes repository boundary: {rel_dir / dirname}")
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        target_dir = dest_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        for filename in filenames:
            src_file = current_path / filename
            if src_file.is_symlink():
                target = src_file.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(f"Symlink escapes repository boundary: {rel_dir / filename}")
                continue
            if src_file.is_file():
                shutil.copy2(src_file, target_dir / filename)


class SandboxProvider(ABC):
    """Abstract sandbox provider for isolated test execution."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this sandbox provider can execute isolated containers."""

    @abstractmethod
    def execute(
        self,
        repository_path: Path,
        command: CommandSpec,
        timeout_seconds: int = 60,
    ) -> ExecutionResult:
        """Execute an approved command in an isolated sandbox."""


class DockerSandboxProvider(SandboxProvider):
    """Docker-backed isolated execution provider with strict security controls."""

    def is_available(self) -> bool:
        if shutil.which("docker") is None:
            return False
        try:
            proc = subprocess.run(
                ["docker", "info"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def execute(
        self,
        repository_path: Path,
        command: CommandSpec,
        timeout_seconds: int = 60,
    ) -> ExecutionResult:
        validate_command(command)

        if not self.is_available():
            return ExecutionResult(
                command=command,
                execution_status=StageStatus.SKIPPED,
                failure_details=[
                    "Docker sandbox is unavailable; execution skipped (host fallback disabled)."
                ],
            )

        container_name = f"repoforge-verify-{uuid4().hex[:8]}"
        workdir_posix = PurePosixPath("/workspace")
        if command.working_dir != ".":
            workdir_posix = workdir_posix / PurePosixPath(command.working_dir)

        with tempfile.TemporaryDirectory(prefix="repoforge_sandbox_") as temp_dir:
            workspace = Path(temp_dir) / "workspace"
            workspace.mkdir(parents=True, exist_ok=True)
            _copy_repo_safely(repository_path, workspace)

            docker_cmd = [
                "docker",
                "run",
                "--rm",
                "--name",
                container_name,
                "--network",
                "none",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=64m",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--user",
                "65534:65534",
                "--cpus",
                "1",
                "--memory",
                "512m",
                "--pids-limit",
                "64",
                "-e",
                "HOME=/tmp",
                "-e",
                "PYTHONDONTWRITEBYTECODE=1",
                "-e",
                "PYTHONUNBUFFERED=1",
                "-v",
                f"{workspace.resolve()}:/workspace:ro",
                "-w",
                str(workdir_posix),
                command.docker_image,
                command.executable,
                *command.args,
            ]

            clean_env = {"PATH": os.environ.get("PATH", "")}
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(
                    docker_cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    env=clean_env,
                    check=False,
                )
                duration = round(time.perf_counter() - t0, 4)
                stdout_summary, out_trunc = _truncate_and_sanitize(proc.stdout or "")
                stderr_summary, err_trunc = _truncate_and_sanitize(proc.stderr or "")
                combined = f"{stdout_summary}\n{stderr_summary}".lower()
                missing_deps = any(pat in combined for pat in _MISSING_DEP_PATTERNS)

                if missing_deps and proc.returncode != 0:
                    return ExecutionResult(
                        command=command,
                        execution_status=StageStatus.SKIPPED,
                        exit_code=proc.returncode,
                        duration_seconds=duration,
                        stdout_summary=stdout_summary,
                        stderr_summary=stderr_summary,
                        output_truncated=out_trunc or err_trunc,
                        missing_dependencies=True,
                        failure_details=[
                            "Execution skipped due to missing dependencies in offline sandbox."
                        ],
                    )

                status = StageStatus.PASSED if proc.returncode == 0 else StageStatus.FAILED
                failures = (
                    []
                    if proc.returncode == 0
                    else [f"Command exited with non-zero code {proc.returncode}."]
                )
                return ExecutionResult(
                    command=command,
                    execution_status=status,
                    exit_code=proc.returncode,
                    duration_seconds=duration,
                    stdout_summary=stdout_summary,
                    stderr_summary=stderr_summary,
                    output_truncated=out_trunc or err_trunc,
                    failure_details=failures,
                )

            except subprocess.TimeoutExpired as exc:
                duration = round(time.perf_counter() - t0, 4)
                subprocess.run(
                    ["docker", "rm", "-f", container_name],
                    capture_output=True,
                    check=False,
                    timeout=5,
                )
                stdout_raw = (
                    exc.stdout.decode("utf-8", errors="replace")
                    if isinstance(exc.stdout, bytes)
                    else (exc.stdout or "")
                )
                stderr_raw = (
                    exc.stderr.decode("utf-8", errors="replace")
                    if isinstance(exc.stderr, bytes)
                    else (exc.stderr or "")
                )
                stdout_summary, out_trunc = _truncate_and_sanitize(stdout_raw)
                stderr_summary, err_trunc = _truncate_and_sanitize(stderr_raw)
                return ExecutionResult(
                    command=command,
                    execution_status=StageStatus.FAILED,
                    exit_code=None,
                    duration_seconds=duration,
                    stdout_summary=stdout_summary,
                    stderr_summary=stderr_summary,
                    output_truncated=out_trunc or err_trunc,
                    timed_out=True,
                    failure_details=[f"Sandbox execution timed out after {timeout_seconds}s."],
                )
