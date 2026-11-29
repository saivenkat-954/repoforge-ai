# RepoForge AI — Task Quality Evaluation Rubric

## Evaluation Dimensions

| Dimension | Automated Signal | Scale | Description |
| :--- | :--- | :--- | :--- |
| **Specificity** | `instruction_clarity` | 0–100 | Identifies concrete symbols, files, and requirements without vague boilerplate. |
| **Repository Relevance** | `repository_relevance` | 0–100 | Grounded in candidate and test files discovered by repository intelligence. |
| **Actionability** | `task_completeness` | 0–100 | Provides complete title, description, difficulty, files, requirements, criteria, and scenarios. |
| **Acceptance Criteria** | `acceptance_criteria` | 0–100 | States measurable, observable outcomes (return values, errors, state changes). |
| **Testability** | `testability` | 0–100 | Includes concrete, reproducible test scenarios. |
| **Originality** | `semantic_originality_penalty` | 0–100 | Measures distinctiveness against other tasks in the same batch (`SequenceMatcher`). |
| **Correctness** | Human Review Required | Manual | Confirms the task accurately reflects runtime semantics and intended behavior. |

## Important Distinctions

- **Structural Validation (`validator.py`)** verifies schema conformance, repository-relative file existence, non-empty specificity, and near-duplicate rejection.
- **Automated Quality Scoring (`scorer.py`)** measures heuristic clarity, relevance, criteria observability, testability, difficulty calibration, and completeness.
- **Human Evaluation** is required to establish semantic correctness; automated scores never claim proof of runtime correctness.
