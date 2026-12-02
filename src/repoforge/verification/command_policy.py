"""Strict command allowlist and argument validation for sandboxed test execution."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from repoforge.verification.models import CommandSpec

_SHELL_METACHAR_RE = re.compile(r"[;&|`$><(){}\n\r\\]")

APPROVED_COMMANDS: dict[str, set[tuple[str, ...]]] = {
    "pytest": {
        ("pytest",),
    },
    "python": {
        ("python", "-m", "pytest"),
        ("python", "-m", "unittest"),
    },
    "npm": {
        ("npm", "test"),
    },
    "go": {
        ("go", "test"),
    },
    "mvn": {
        ("mvn", "test"),
    },
}

_SAFE_ARG_RE = re.compile(r"^[A-Za-z0-9_./:=,@+-]+$")
_DOCKER_IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}\Z")


class CommandPolicyError(ValueError):
    """Raised when a command violates the sandbox execution allowlist."""


def _validate_token(token: str) -> None:
    if not token or _SHELL_METACHAR_RE.search(token):
        raise CommandPolicyError(f"Unsafe token rejected by command policy: {token!r}")
    if not _SAFE_ARG_RE.match(token):
        raise CommandPolicyError(f"Disallowed characters in command token: {token!r}")


def _validate_working_dir(working_dir: str) -> None:
    if not working_dir or _SHELL_METACHAR_RE.search(working_dir):
        raise CommandPolicyError(f"Unsafe working directory: {working_dir!r}")
    posix = PurePosixPath(working_dir.replace("\\", "/"))
    if posix.is_absolute() or ".." in posix.parts:
        raise CommandPolicyError(
            f"Working directory must be relative to repository root: {working_dir!r}"
        )


def _validate_docker_image(docker_image: str) -> None:
    if not isinstance(docker_image, str) or not docker_image or not docker_image.strip():
        raise CommandPolicyError(f"Docker image must be a non-empty string: {docker_image!r}")
    if docker_image.startswith("-"):
        raise CommandPolicyError(f"Docker image must not start with '-': {docker_image!r}")
    if ".." in docker_image or "//" in docker_image:
        raise CommandPolicyError(f"Malformed Docker image reference: {docker_image!r}")
    if not _DOCKER_IMAGE_RE.match(docker_image):
        raise CommandPolicyError(f"Unsafe or malformed Docker image reference: {docker_image!r}")


def validate_command(spec: CommandSpec) -> CommandSpec:
    """Validate that a CommandSpec matches the strict allowlist with safe arguments."""
    _validate_token(spec.executable)
    _validate_working_dir(spec.working_dir)
    _validate_docker_image(spec.docker_image)

    for arg in spec.args:
        _validate_token(arg)

    if spec.executable not in APPROVED_COMMANDS:
        raise CommandPolicyError(f"Executable not in allowlist: {spec.executable!r}")

    full_tokens = (spec.executable, *spec.args)
    allowed_prefixes = APPROVED_COMMANDS[spec.executable]

    matched_prefix = next(
        (prefix for prefix in allowed_prefixes if full_tokens[: len(prefix)] == prefix),
        None,
    )
    if matched_prefix is None:
        raise CommandPolicyError(
            f"Command does not match an approved invocation for {spec.executable}: {full_tokens}"
        )

    # Disallow arbitrary code-execution flags such as python -c or node -e
    for flag in ("-c", "-e", "--eval", "--exec"):
        if flag in spec.args:
            raise CommandPolicyError(f"Disallowed flag in command arguments: {flag!r}")

    return spec
