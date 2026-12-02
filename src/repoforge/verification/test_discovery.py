"""Safe, manifest-driven test framework and command discovery."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from repoforge.intelligence.framework_detector import load_dependencies
from repoforge.scanner import scan_repository
from repoforge.verification.command_policy import CommandPolicyError, validate_command
from repoforge.verification.models import CommandSpec, TestDiscoveryStatus


@dataclass
class TestDiscoveryResult:
    status: TestDiscoveryStatus
    discovered_frameworks: list[str] = field(default_factory=list)
    approved_commands: list[CommandSpec] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def _has_pytest_config(root: Path) -> bool:
    if (root / "pytest.ini").is_file() or (root / "conftest.py").is_file():
        return True
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            if "pytest" in data.get("tool", {}):
                return True
        except (tomllib.TOMLDecodeError, OSError):
            pass
    return False


def discover_tests(repository_path: str | Path) -> TestDiscoveryResult:
    """
    Discover supported test frameworks and safe test commands from manifests.

    Does not invent missing test commands or execute repository code.
    """
    root = Path(repository_path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Invalid repository directory: {root}")

    scan = scan_repository(str(root))
    languages = set(scan.get("languages", {}).keys())
    test_files = scan.get("test_files", [])
    dependencies = load_dependencies(root)

    frameworks: list[str] = []
    commands: list[CommandSpec] = []
    warnings: list[str] = []
    limitations: list[str] = []

    # 1. Python (pytest / unittest)
    if "Python" in languages:
        py_tests = [p for p in test_files if p.endswith(".py")]
        has_pytest = "pytest" in dependencies or _has_pytest_config(root)
        if has_pytest:
            frameworks.append("pytest")
            spec = CommandSpec(
                executable="python",
                args=["-m", "pytest", "-q", "-o", "cache_dir=/tmp/pytest_cache"],
                working_dir=".",
                framework="pytest",
                language="Python",
                docker_image="python:3.11-slim",
            )
            commands.append(validate_command(spec))
        elif py_tests:
            frameworks.append("unittest")
            unittest_args = ["-m", "unittest", "discover"]
            if (root / "tests").is_dir():
                unittest_args.extend(["-s", "tests"])
            elif (root / "test").is_dir():
                unittest_args.extend(["-s", "test"])
            spec = CommandSpec(
                executable="python",
                args=unittest_args,
                working_dir=".",
                framework="unittest",
                language="Python",
                docker_image="python:3.11-slim",
            )
            commands.append(validate_command(spec))

    # 2. JavaScript / TypeScript (npm test)
    if "JavaScript" in languages or "TypeScript" in languages:
        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
                scripts = pkg.get("scripts", {})
                test_script = scripts.get("test") if isinstance(scripts, dict) else None
                if isinstance(test_script, str) and test_script.strip():
                    if "no test specified" in test_script.lower():
                        warnings.append(
                            "package.json contains placeholder 'no test specified' script."
                        )
                    else:
                        frameworks.append("npm test")
                        spec = CommandSpec(
                            executable="npm",
                            args=["test"],
                            working_dir=".",
                            framework="npm test",
                            language="JavaScript/TypeScript",
                            docker_image="node:20-slim",
                        )
                        try:
                            commands.append(validate_command(spec))
                        except CommandPolicyError as exc:
                            warnings.append(str(exc))
            except (json.JSONDecodeError, OSError):
                warnings.append("Could not parse package.json for test script discovery.")

    # 3. Go (go test)
    if "Go" in languages:
        go_tests = [p for p in test_files if p.endswith("_test.go")]
        if (root / "go.mod").is_file() or go_tests:
            frameworks.append("go test")
            spec = CommandSpec(
                executable="go",
                args=["test", "./..."],
                working_dir=".",
                framework="go test",
                language="Go",
                docker_image="golang:1.22-alpine",
            )
            commands.append(validate_command(spec))

    # 4. Java (Maven test)
    if "Java" in languages and (root / "pom.xml").is_file():
        frameworks.append("maven")
        spec = CommandSpec(
            executable="mvn",
            args=["test", "-o"],
            working_dir=".",
            framework="maven",
            language="Java",
            docker_image="maven:3.9-eclipse-temurin-21",
        )
        commands.append(validate_command(spec))

    # 5. C / C++
    if "C" in languages or "C++" in languages:
        limitations.append(
            "C/C++ test execution is unsupported or environment-dependent "
            "without a configured safe test runner."
        )

    if commands:
        status = TestDiscoveryStatus.FOUND
    elif limitations and not languages - {"C", "C++"}:
        status = TestDiscoveryStatus.UNSUPPORTED
    else:
        status = TestDiscoveryStatus.NONE_FOUND
        if not warnings:
            warnings.append("No supported runnable test commands discovered in repository.")

    return TestDiscoveryResult(
        status=status,
        discovered_frameworks=sorted(set(frameworks)),
        approved_commands=commands,
        warnings=warnings,
        limitations=limitations,
    )
