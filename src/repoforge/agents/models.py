"""Provider-neutral input and result models for coding agent adapters."""

from __future__ import annotations

from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from repoforge.task_generation.schemas import CodingTask


class AgentExecutionStatus(StrEnum):
    """Terminal outcome reported by an agent adapter."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class AgentInput(BaseModel):
    """Validated task and workspace context supplied to an agent adapter.

    The task is revalidated and reconstructed on input so invalid mutations are
    rejected and an adapter's changes do not mutate the caller's task object.
    """

    task: CodingTask
    workspace_path: Path
    run_id: str = Field(min_length=1)

    @field_validator("task")
    @classmethod
    def validate_task(cls, value: CodingTask) -> CodingTask:
        task_data = value.model_dump(mode="python")
        return CodingTask.model_validate(task_data)

    @field_validator("run_id")
    @classmethod
    def validate_run_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("run_id cannot be empty")
        return value


class AgentResult(BaseModel):
    """Execution outcome returned by an agent adapter.

    ``patch`` is raw, untrusted unified-diff text. Its presence does not mean it
    is a valid diff or safe to apply. Parsing, path validation, and application
    are responsibilities of a later integration layer.
    """

    status: AgentExecutionStatus
    patch: str | None = Field(
        default=None,
        description=(
            "Raw, untrusted unified-diff text; not validated or safe to apply "
            "merely because it is present."
        ),
    )
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float | None = Field(default=None, ge=0)
    error_message: str | None = None
    error_type: str | None = None

    @field_validator("duration_seconds")
    @classmethod
    def validate_finite_duration(cls, value: float | None) -> float | None:
        if value is not None and not isfinite(value):
            raise ValueError("duration_seconds must be finite")
        return value

    @field_validator("error_message", "error_type")
    @classmethod
    def validate_nonblank_error_detail(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Error details cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_status_and_error(self) -> Self:
        has_error = self.error_message is not None or self.error_type is not None
        if self.status is AgentExecutionStatus.SUCCEEDED and has_error:
            raise ValueError("A successful execution cannot contain error details")
        if self.status is AgentExecutionStatus.FAILED and not has_error:
            raise ValueError("A failed execution must include error information")
        return self
