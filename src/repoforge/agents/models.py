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
    baseline_commit: str | None = None

    @field_validator("task")
    @classmethod
    def validate_task(cls, value: CodingTask) -> CodingTask:
        task_data = value.model_dump(mode="python")
        validated = CodingTask.model_validate(task_data)
        if not isinstance(validated, CodingTask):
            raise TypeError("Expected CodingTask from model_validate()")
        return validated

    @field_validator("run_id")
    @classmethod
    def validate_run_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("run_id cannot be empty")
        return value

    @field_validator("baseline_commit")
    @classmethod
    def validate_baseline_commit(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("baseline_commit cannot be blank")
        return value.strip() if value is not None else None


class AgentResult(BaseModel):
    """Execution outcome returned by an agent adapter.

    Contract for ``patch`` capture, redaction, storage, and replay:
    - Adapters capture raw repository diffs and apply secret redaction before
      storing ``patch`` in ``AgentResult`` for audit/reporting safety.
    - When redaction alters ``patch``, ``patch_redacted`` is set to ``True``.
    - A redacted patch is NOT guaranteed to be replay-safe (context/removed
      lines may no longer match, or added lines may contain ``[REDACTED]``).
    - Verification should inspect the isolated workspace directly or fail
      explicitly via ``RepositoryWorkspace.apply_agent_result()`` when
      ``patch_redacted`` is ``True``.
    """

    status: AgentExecutionStatus
    patch: str | None = Field(
        default=None,
        description=(
            "Raw, untrusted unified-diff text (secret-redacted for reporting); "
            "not guaranteed replay-safe when patch_redacted is True."
        ),
    )
    patch_redacted: bool = Field(
        default=False,
        description="True when secret redaction modified AgentResult.patch, making replay unsafe.",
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
