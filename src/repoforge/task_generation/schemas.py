from enum import StrEnum

from pydantic import BaseModel, Field, model_validator


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class AcceptanceCriterion(BaseModel):
    description: str = Field(min_length=10)


class CodingTask(BaseModel):
    task_id: str
    title: str = Field(min_length=10, max_length=120)
    description: str = Field(min_length=30)
    difficulty: Difficulty

    relevant_files: list[str] = Field(min_length=1)
    requirements: list[str] = Field(min_length=1)
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=2)
    test_scenarios: list[str] = Field(min_length=2)

    @model_validator(mode="after")
    def validate_task_content(self):
        if not self.task_id.strip():
            raise ValueError("task_id cannot be empty")

        if not self.relevant_files:
            raise ValueError("At least one relevant file is required")

        return self
