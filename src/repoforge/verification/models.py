"""Pydantic schemas and explicit status enums for behavioral verification."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class VerificationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    ERROR = "error"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"


class StageStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class TestDiscoveryStatus(StrEnum):
    __test__ = False

    FOUND = "found"
    NONE_FOUND = "none_found"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class SandboxStatus(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    SKIPPED = "skipped"


class BehavioralStatus(StrEnum):
    BASELINE_TESTS_PASSED = "baseline_tests_passed"
    BASELINE_TESTS_FAILED = "baseline_tests_failed"
    NOT_EXECUTED = "not_executed"
    BLOCKED = "blocked"
    UNSUPPORTED = "unsupported"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"


class CommandSpec(BaseModel):
    executable: str
    args: list[str] = Field(default_factory=list)
    working_dir: str = "."
    framework: str
    language: str
    docker_image: str


class TaskVerificationResult(BaseModel):
    task_id: str
    title: str | None = None
    schema_valid: bool
    evidence_valid: bool
    symbol_resolution_status: StageStatus = StageStatus.SKIPPED
    resolved_symbols: list[str] = Field(default_factory=list)
    unresolved_symbols: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    behavioral_verification_status: BehavioralStatus = BehavioralStatus.REQUIRES_HUMAN_REVIEW
    requires_human_review: bool = True


class ExecutionResult(BaseModel):
    command: CommandSpec
    execution_status: StageStatus
    exit_code: int | None = None
    duration_seconds: float | None = None
    stdout_summary: str = ""
    stderr_summary: str = ""
    output_truncated: bool = False
    missing_dependencies: bool = False
    timed_out: bool = False
    failure_details: list[str] = Field(default_factory=list)


class VerificationReport(BaseModel):
    verification_id: str
    repository_identifier: str
    task_id: str | None = None
    timestamp_utc: str

    verification_status: VerificationStatus
    schema_valid: bool | None = None
    evidence_valid: bool | None = None
    test_discovery_status: TestDiscoveryStatus
    sandbox_status: SandboxStatus
    execution_status: StageStatus
    behavioral_verification_status: BehavioralStatus

    discovered_test_frameworks: list[str] = Field(default_factory=list)
    approved_commands: list[CommandSpec] = Field(default_factory=list)
    executed_commands: list[CommandSpec] = Field(default_factory=list)
    execution_results: list[ExecutionResult] = Field(default_factory=list)
    task_results: list[TaskVerificationResult] = Field(default_factory=list)

    exit_code: int | None = None
    duration_seconds: float | None = None
    stdout_summary: str = ""
    stderr_summary: str = ""
    failure_details: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    requires_human_review: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)
