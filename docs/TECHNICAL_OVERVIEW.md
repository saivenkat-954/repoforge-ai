# RepoForge AI — Technical Overview

## Core Subsystems

- **Scanner (`repoforge.scanner`, `repoforge.intelligence.file_discovery`):** Walks repositories while skipping virtual environments, VCS metadata, build artifacts, and vendor directories, using cross-platform symlink and Windows NTFS junction/reparse-point containment checks.
- **Repository Intelligence (`repoforge.analyzer`, `repoforge.intelligence`):**
  - `ast_analyzer.py`: Python `ast` extraction (1 MB file cap) for functions, async functions, parameters, return annotations, decorators, classes, methods, docstrings, and imports.
  - `language_analyzer.py`: Deterministic regex and comment/string-aware brace-matching structural extraction for JavaScript, TypeScript, Go, Java, C, and C++ with explicit `limitations` and `errors`.
  - `framework_detector.py`: Manifest-driven detection across `requirements.txt`, `pyproject.toml`, `package.json`, `go.mod`, `pom.xml`, `build.gradle`, and `build.gradle.kts`.
  - `api_analyzer.py` & `architecture.py`: Endpoint extraction and top-level layout inspection.
- **Task Generation (`repoforge.task_generation`):**
  - `context_builder.py`: Builds bounded source excerpts (`12,000` chars) and full-file references.
  - `evidence_detector.py`: Python AST + function-scoped taint analysis and conservative non-Python structural heuristics.
  - `task_generator.py`: Evidence-driven task synthesis across `feature`, `bug_fix`, `refactoring`, `api`, `security`, and `performance`, with optional `--category` filtering, `base_commit` capture (`pipeline.py`), and proportional category/file/symbol diversity balancing.
  - `diversity.py` & `difficulty.py`: Canonical full-task `SequenceMatcher` similarity and explainable difficulty calibration.
- **Validation & Scoring (`repoforge.validator`, `repoforge.scorer`):** Independent verification of schemas, relative paths, and duplicates paired with verified-only quality metrics.
- **Verification & Agent Evaluation (`repoforge.verification`, `repoforge.agents`, `repoforge.evaluation`):**
  - `RepositoryWorkspace` creates isolated temporary Git clones with baseline-aware patch capture and hardened Git patch parsing.
  - `CodexAdapter` runs `codex exec --sandbox workspace-write --json` with secret redaction and bounded Markdown stdout.
  - `evaluate_task()` combines agent execution with independent verification into `AgentEvaluationReport` (`task_correctness_status`, `changed_files`, `human_review_required=True`).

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

### Validation & Scoring Layers

1. **Structural Validation (`validator.py`):** Enforces `CodingTask` Pydantic v2 schema, repository-relative file existence (blocking path traversal), non-vague specificity, and near-duplicate rejection (`>= 0.82` similarity).
2. **Automated Quality Scoring (`scorer.py`):** Deterministic weighted scoring across 6 automated dimensions totaling 100 points (`instruction_clarity`: 25, `repository_relevance`: 25, `acceptance_criteria`: 20, `testability`: 15, `difficulty_calibration`: 10, `task_completeness`: 5) plus a `-15` batch semantic originality penalty when similarity `>= 0.80`. Primary averages are computed strictly over verified tasks.
3. **Human Evaluation:** Required for `correctness_status`. Automated scores and structural validation do not prove runtime semantic correctness.

## Benchmarking (`repoforge.benchmarking`)

`repoforge.benchmarking` provides an offline, deterministic benchmark suite across `benchmarks/fixtures/` covering all 7 supported languages, exporting `benchmark_results.json`, `benchmark_summary.csv`, `benchmark_report.md`, and `evaluation_rubric.md` to `benchmarks/results/`.

| Fixture | Languages | Frameworks / Manifests | Notable Signals |
| :--- | :--- | :--- | :--- |
| `python_service` | Python | FastAPI, Pytest (`requirements.txt`) | Route decorator, nested loops, untrusted path, `TODO` |
| `js_ts_web` | JavaScript, TypeScript | Express.js (`package.json`, `tsconfig.json`) | Interfaces, types, classes, arrow functions, Express route, `TODO` |
| `go_api` | Go | Gin (`go.mod`) | Structs, interfaces, receiver methods, Gin route, `TODO` |
| `java_backend` | Java | Spring Boot, JUnit (`pom.xml`) | Interfaces, classes, constructors, `@GetMapping`, `TODO` |
| `c_cpp_engine` | C, C++ | `CMakeLists.txt` | `#include`s, structs, namespaces, classes, wide-parameter function, `TODO` |
| `polyglot_mixed` | Python, TypeScript, JavaScript | Mixed | Malformed `broken.js` (unbalanced braces) + unsupported `NOTES.txt` |

**Benchmark Commands & Metrics:**
- Commands: `python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4` and `python -m repoforge.cli benchmark --repo benchmarks/fixtures/python_service --count 4`
- Metrics: files scanned, source files analyzed, test files detected, verification success rate (`verified / generated * 100`), verified average quality score, timing stats (`min_seconds`, `median_seconds`, `max_seconds` via `time.perf_counter()`), and tasks per second.
- Measured suite results (`bench-6c9e0d69`): `6` fixtures, `15/15` verified (`100.0%`), `0` rejected, `97.33` mean verified quality score, `55.84` mean semantic diversity score, `1` unsupported analysis warning (`polyglot_mixed/broken.js`), `0.106424s` total wall-clock duration.
