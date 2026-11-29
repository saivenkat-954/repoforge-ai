# RepoForge AI — Task Quality Evaluation Methodology

## Seven-Dimension Evaluation Rubric

| Dimension | Automated Signal | Scale | Focus |
| :--- | :--- | :--- | :--- |
| **Specificity** | `instruction_clarity` | 0–100 | Concrete symbols, file references, and absence of vague boilerplate |
| **Repository Relevance** | `repository_relevance` | 0–100 | Grounding in candidate and test files discovered by repository intelligence |
| **Actionability** | `task_completeness` | 0–100 | Completeness of title, description, difficulty, files, requirements, criteria, and scenarios |
| **Acceptance Criteria** | `acceptance_criteria` | 0–100 | Observable outcomes (return values, errors, state changes) |
| **Testability** | `testability` | 0–100 | Concrete, reproducible test scenarios |
| **Originality** | `semantic_originality_penalty` | 0–100 | Pairwise distinctiveness (`SequenceMatcher` across full task text) |
| **Correctness** | Human Review Required | Manual | Runtime semantic accuracy relative to repository behavior |

## Separation of Verification Layers

1. **Structural Validation (`validator.py`):** Enforces `CodingTask` Pydantic schema, repository-relative file existence, non-vague specificity, and near-duplicate rejection (`>= 0.82` similarity).
2. **Automated Quality Scoring (`scorer.py`):** Deterministic weighted scoring (100-point scale) plus batch semantic originality penalty (`-15` when similarity `>= 0.80`). Primary averages are computed strictly over verified tasks.
3. **Human Evaluation:** Required for `correctness_status`. Automated scores and structural validation do not prove runtime semantic correctness.
