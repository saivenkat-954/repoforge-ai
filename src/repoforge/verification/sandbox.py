"""Isolated sandbox abstraction and Docker execution provider."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath
from uuid import uuid4

from repoforge.intelligence.file_discovery import (
    is_ignored_dir,
    is_symlink_or_junction,
    is_within_root,
)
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

_EXTERNAL_OFFLINE_PATTERNS = (
    "could not resolve dependencies",
    "repository is offline",
    "missing go.sum entry",
    "executable file not found",
)
_NO_MODULE_NAMED_RE = re.compile(
    r"no module named\s+['\"]?([A-Za-z0-9_.-]+)['\"]?",
    re.IGNORECASE,
)
_CANNOT_FIND_MODULE_RE = re.compile(
    r"cannot find module\s+['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)
_SHELL_NOT_FOUND_RE = re.compile(
    r"(?:^|\n)(?:[^:\n]+:\s*)*(?:[0-9]+:\s*)?([A-Za-z0-9_.-]+):\s*(?:command )?not found\b",
    re.IGNORECASE,
)
_KNOWN_PYTHON_RUNNERS = frozenset({"pytest", "_pytest", "nose", "nose2", "coverage", "tox"})
_KNOWN_JS_RUNNERS = frozenset({"jest", "vitest", "mocha", "ts-node", "tsx"})
_INTERNAL_PYTHON_ROOTS = frozenset({"src", "app", "tests", "test"})

_SECRET_REDACTION_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_.-]{8,}['\"]?"
)


def _truncate_and_sanitize(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    sanitized = _SECRET_REDACTION_RE.sub(r"\1=[REDACTED]", text)
    if len(sanitized) <= limit:
        return sanitized, False
    return sanitized[:limit] + "\n...[truncated]", True


def _normalize_py_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name.strip()).lower()


def _declared_python_deps(repo_root: Path, working_dir: str) -> set[str]:
    deps: set[str] = set()
    roots = [repo_root]
    if working_dir != ".":
        roots.append(repo_root / working_dir)

    for root in roots:
        if not root.is_dir():
            continue
        for req_file in root.glob("requirements*.txt"):
            try:
                for raw_line in req_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = raw_line.split("#", 1)[0].strip()
                    if not line or line.startswith(("-", "--")):
                        continue
                    pkg = re.split(r"[<>=!~;\[\s]", line, maxsplit=1)[0]
                    if pkg:
                        deps.add(_normalize_py_pkg(pkg))
            except OSError:
                continue

        pyproject = root / "pyproject.toml"
        if pyproject.is_file():
            try:
                data = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
            except (OSError, tomllib.TOMLDecodeError):
                continue
            project = data.get("project")
            if isinstance(project, dict):
                raw_deps: list[str] = []
                if isinstance(project.get("dependencies"), list):
                    raw_deps.extend(d for d in project["dependencies"] if isinstance(d, str))
                opt = project.get("optional-dependencies")
                if isinstance(opt, dict):
                    for group_deps in opt.values():
                        if isinstance(group_deps, list):
                            raw_deps.extend(d for d in group_deps if isinstance(d, str))
                for entry in raw_deps:
                    pkg = re.split(r"[<>=!~;\[\s]", entry.strip(), maxsplit=1)[0]
                    if pkg:
                        deps.add(_normalize_py_pkg(pkg))
    return deps


def _declared_js_deps(repo_root: Path, working_dir: str) -> set[str]:
    deps: set[str] = set()
    roots = [repo_root]
    if working_dir != ".":
        roots.append(repo_root / working_dir)
    for root in roots:
        pkg_json = root / "package.json"
        if not pkg_json.is_file():
            continue
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for section in (
            "dependencies",
            "devDependencies",
            "peerDependencies",
            "optionalDependencies",
        ):
            block = data.get(section)
            if isinstance(block, dict):
                deps.update(str(k) for k in block)
    return deps


def _is_repo_internal_python_module(mod_name: str, repo_root: Path, working_dir: str) -> bool:
    top_level = mod_name.split(".")[0].strip()
    if not top_level:
        return True
    if top_level.lower() in _INTERNAL_PYTHON_ROOTS:
        return True
    candidate_roots = [repo_root, repo_root / "src"]
    if working_dir != ".":
        candidate_roots.extend([repo_root / working_dir, repo_root / working_dir / "src"])
    return any(
        (base / top_level).is_dir() or (base / f"{top_level}.py").is_file()
        for base in candidate_roots
    )


def _js_package_name(mod_name: str) -> str:
    if mod_name.startswith("@"):
        parts = mod_name.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else mod_name
    return mod_name.split("/")[0]


def _has_missing_external_dependency(combined: str, repo_root: Path, working_dir: str) -> bool:
    lowered = combined.lower()
    if any(pat in lowered for pat in _EXTERNAL_OFFLINE_PATTERNS):
        return True

    py_matches = [m.group(1) for m in _NO_MODULE_NAMED_RE.finditer(combined)]
    if py_matches:
        declared_py = _declared_python_deps(repo_root, working_dir)
        for mod_name in py_matches:
            if _is_repo_internal_python_module(mod_name, repo_root, working_dir):
                return False
            top_level = _normalize_py_pkg(mod_name.split(".")[0])
            if top_level not in _KNOWN_PYTHON_RUNNERS and top_level not in declared_py:
                return False
        return True

    js_matches = [m.group(1) for m in _CANNOT_FIND_MODULE_RE.finditer(combined)]
    if js_matches:
        declared_js = _declared_js_deps(repo_root, working_dir)
        for mod_name in js_matches:
            if mod_name.startswith((".", "/")) or ":" in mod_name:
                return False
            pkg_name = _js_package_name(mod_name)
            if pkg_name not in _KNOWN_JS_RUNNERS and pkg_name not in declared_js:
                return False
        return True

    shell_missing = [m.group(1).lower() for m in _SHELL_NOT_FOUND_RE.finditer(combined)]
    if shell_missing:
        declared_js = _declared_js_deps(repo_root, working_dir)
        known_runners = _KNOWN_PYTHON_RUNNERS | _KNOWN_JS_RUNNERS
        if all(cmd in known_runners or cmd in declared_js for cmd in shell_missing):
            return True

    return False


def _copy_repo_safely(source_root: Path, dest_root: Path) -> None:
    """Copy repository into an isolated workspace while blocking symlink escapes."""
    resolved_root = source_root.resolve()

    for current_dir, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current_path = Path(current_dir)
        rel_dir = current_path.relative_to(resolved_root)

        kept_dirs: list[str] = []
        for dirname in dirnames:
            if is_ignored_dir(dirname, _SKIP_COPY_DIRS):
                continue
            candidate_dir = current_path / dirname
            if is_symlink_or_junction(candidate_dir):
                target = candidate_dir.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(
                        f"Symlink or junction escapes repository boundary: {rel_dir / dirname}"
                    )
                continue
            if not is_within_root(candidate_dir, resolved_root):
                raise ValueError(f"Directory escapes repository boundary: {rel_dir / dirname}")
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        target_dir = dest_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        for filename in filenames:
            src_file = current_path / filename
            if is_symlink_or_junction(src_file):
                target = src_file.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(
                        f"Symlink or junction escapes repository boundary: {rel_dir / filename}"
                    )
                continue
            if is_within_root(src_file, resolved_root) and src_file.is_file():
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
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError(
                f"timeout_seconds must be a finite positive number, got {timeout_seconds!r}"
            )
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

            def _force_remove_container() -> None:
                try:
                    subprocess.run(
                        ["docker", "rm", "-f", container_name],
                        capture_output=True,
                        env=clean_env,
                        check=False,
                        timeout=5,
                    )
                except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
                    pass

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
                combined = f"{stdout_summary}\n{stderr_summary}"
                missing_deps = _has_missing_external_dependency(
                    combined, workspace, command.working_dir
                )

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

                if proc.returncode == 125:
                    return ExecutionResult(
                        command=command,
                        execution_status=StageStatus.ERROR,
                        exit_code=proc.returncode,
                        duration_seconds=duration,
                        stdout_summary=stdout_summary,
                        stderr_summary=stderr_summary,
                        output_truncated=out_trunc or err_trunc,
                        failure_details=["Docker sandbox infrastructure failure (exit code 125)."],
                    )

                if proc.returncode == 126:
                    return ExecutionResult(
                        command=command,
                        execution_status=StageStatus.ERROR,
                        exit_code=proc.returncode,
                        duration_seconds=duration,
                        stdout_summary=stdout_summary,
                        stderr_summary=stderr_summary,
                        output_truncated=out_trunc or err_trunc,
                        failure_details=["Sandbox command could not be invoked (exit code 126)."],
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
                _force_remove_container()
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
            except (OSError, subprocess.SubprocessError) as exc:
                duration = round(time.perf_counter() - t0, 4)
                detail, _ = _truncate_and_sanitize(str(exc))
                return ExecutionResult(
                    command=command,
                    execution_status=StageStatus.FAILED,
                    exit_code=None,
                    duration_seconds=duration,
                    failure_details=[f"Sandbox execution failed: {detail}"],
                )
            except BaseException:
                _force_remove_container()
                raise
