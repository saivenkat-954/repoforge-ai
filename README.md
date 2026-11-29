# RepoForge AI

Deterministic, repository-aware coding task generation, validation, and quality scoring engine.

## Project Overview

RepoForge AI analyzes local software repositories and generates structured, verifiable coding tasks grounded in real source-code evidence. Instead of producing generic prompts disconnected from the codebase, it inspects repository files, extracts structural symbols and dependency manifests, detects actionable engineering signals, validates every generated task against the actual repository on disk, and scores task quality across six weighted dimensions.

**Target Users & Use Cases:**
- Engineering teams creating repository-specific onboarding, refactoring, or hardening tasks.
- Benchmark and evaluation authors needing validated, schema-checked coding tasks tied to real files and symbols.
- Maintainers auditing multi-language codebases for incomplete markers, structural complexity, or missing test coverage.

**Key Differentiators:**
- **Zero external LLM/API requirement:** Deterministic local analysis and task generation.
- **Independent validation:** Every generated task is checked against the target repository for valid relative paths, schema conformance, specificity, and duplicate detection.
- **Verified-only quality metrics:** Primary quality scores, grades, and distributions are computed exclusively from verified tasks, while rejected tasks and analysis limitations are surfaced transparently.

## Architecture

```text
Repository Input
  -> Repository Scanner (scanner.py)
  -> Repository Intelligence (ast_analyzer.py, language_analyzer.py, framework_detector.py, architecture.py)
  -> Context Builder (context_builder.py)
  -> Evidence Detection (evidence_detector.py)
  -> Task Generation & Diversity Selection (task_generator.py, diversity.py, difficulty.py)
  -> Independent Validation (validator.py)
  -> Quality Scoring (scorer.py)
  -> Reporting (exporter.py, cli.py)
```

- **Python AST Analysis:** `PythonASTAnalyzer` parses complete Python source files (within a 1 MB size limit) using Python's `ast` module to extract functions, async functions, parameters, return annotations, decorators, classes, methods, docstrings, and imports.
- **Non-Python Structural Analysis:** `language_analyzer.py` uses deterministic standard-library regex and comment/string-aware brace matching to extract functions, classes, methods, interfaces, type aliases, structs, packages, namespaces, imports, and exports, while explicitly reporting `limitations` and `errors`.
- **Evidence-Aware Task Generation:** `evidence_detector.py` combines Python AST signals (including function-scoped taint tracking for filesystem paths, sensitive calls, database `.execute` calls, nested loops, route decorators, and `TODO`/`FIXME`/`XXX` or `NotImplementedError` markers) with conservative heuristic structural signals for non-Python files.
- **Semantic Diversity:** `_order_diverse_opportunities()` balances categories, files, and target symbols without fabricating unsupported categories. Both generation (`find_similar_tasks`) and validation (`validate_tasks`) share full-task content similarity (`calculate_task_similarity`).
- **Quality Scoring:** `scorer.py` evaluates tasks across six weighted dimensions totaling 100 points (`instruction_clarity`: 25, `repository_relevance`: 25, `acceptance_criteria`: 20, `testability`: 15, `difficulty_calibration`: 10, `task_completeness`: 5) and applies a batch semantic originality penalty (`-15`) when tasks exceed `0.80` similarity.
- **Validation & Rejection Handling:** `validator.py` verifies `CodingTask` schema compliance, repository-relative file existence (blocking path traversal), requirement/criterion specificity, and duplicate/near-duplicate rejection.

## Supported Languages

| Language | Extensions | Analysis Mode |
| :--- | :--- | :--- |
| **Python** | `.py` | Full Python AST analysis (`ast`) |
| **JavaScript** | `.js`, `.jsx` | Heuristic structural analysis (`heuristic_structural`) |
| **TypeScript** | `.ts`, `.tsx` | Heuristic structural analysis (`heuristic_structural`) |
| **Go** | `.go` | Heuristic structural analysis (`heuristic_structural`) |
| **Java** | `.java` | Heuristic structural analysis (`heuristic_structural`) |
| **C** | `.c` | Heuristic structural analysis (`heuristic_structural`) |
| **C++** | `.cpp`, `.cc`, `.cxx`, `.hpp` | Heuristic structural analysis (`heuristic_structural`) |

Framework detection inspects `requirements.txt`, `pyproject.toml`, `package.json`, `go.mod`, `pom.xml`, `build.gradle`, and `build.gradle.kts` (supporting FastAPI, Django, Flask, Streamlit, SQLAlchemy, Pytest, React, Next.js, Express.js, Vue.js, Angular, Gin, Echo, Fiber, Gorilla Mux, Spring Boot, Spring, Quarkus, Micronaut, and JUnit).

## Technology Stack

- **Runtime:** Python >= 3.11, `pydantic>=2.0`
- **Development & Quality:** `pytest>=8.0`, `ruff>=0.8`, `mypy>=1.11`
- **CI:** GitHub Actions (`.github/workflows/ci.yml`)

## Installation

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## Usage

Run via module or installed `repoforge` console script:

```powershell
python -m repoforge.cli generate --repo . --count 5
```

Or using the entry point:

```powershell
repoforge --help
repoforge generate --repo /path/to/repo --count 5 --output ./output
```

**CLI Arguments (`generate`):**
- `--repo` (required): Path to the target repository directory.
- `--count` (optional, default `5`): Number of tasks to generate (`1`–`6`).
- `--output` (optional, default `./output`): Directory for `tasks.json` and `report.md`.

Exit codes: `0` on success, `2` when completed with warnings (rejected tasks, fewer generated tasks than requested, or unsupported-analysis warnings), and `1` on invalid arguments or runtime errors.

## Output

RepoForge writes two files to `--output`:
- `tasks.json`: Complete structured pipeline output including `intelligence`, `context_summary`, `generation` (`tasks`, `verified_tasks`, `rejected_tasks`, `quality_report`, `verified_quality_report`, `diversity`, `validation`), and `execution_summary`.
- `report.md`: Human-readable Markdown report summarizing detected languages/frameworks, verified-only vs. all-generated quality scores, grade and category distributions, semantic diversity score, generated task specifications, a **Rejected Tasks** section with error and duplicate-pair details, and an **Analysis Limitations & Warnings** section.

## Testing and Development

```powershell
python -m pytest -v
python -m ruff check .
python -m ruff format --check .
python -m mypy src/repoforge
```

## Benchmarking & Demo

RepoForge AI includes an offline, deterministic benchmark suite across all seven supported languages (`benchmarks/fixtures/`):

```powershell
python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4
python -m repoforge.cli benchmark --repo benchmarks/fixtures/python_service --count 4
```

This exports `benchmark_results.json`, `benchmark_summary.csv`, `benchmark_report.md`, and `evaluation_rubric.md` to `benchmarks/results/`.

**Measured Suite Summary (`bench-76172521`, 6 fixtures, 3 repetitions):**
- Languages covered: `C, C++, Go, Java, JavaScript, Python, TypeScript`
- Tasks generated / verified / rejected: `15 / 15 / 0` (`100.0%` verification success rate)
- Mean verified quality score: `97.33`
- Mean semantic diversity score: `55.84`
- Unsupported analysis warnings: `1` (`polyglot_mixed/broken.js`)

For full details, see:
- [docs/BENCHMARKING.md](docs/BENCHMARKING.md)
- [docs/EVALUATION_METHODOLOGY.md](docs/EVALUATION_METHODOLOGY.md)
- [docs/BEHAVIORAL_VERIFICATION.md](docs/BEHAVIORAL_VERIFICATION.md)
- [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md)
- [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)
- [docs/TECHNICAL_OVERVIEW.md](docs/TECHNICAL_OVERVIEW.md)

## Independent Verification (`verify`)

Run independent static validation, test discovery, and (when Docker is available) isolated container execution:

```powershell
python -m repoforge.cli verify --repo . --no-execute
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --task-file output/tasks.json
```

See [docs/BEHAVIORAL_VERIFICATION.md](docs/BEHAVIORAL_VERIFICATION.md) and [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) for Docker prerequisites, security controls, and status semantics.

## Coding Agent Evaluation (`evaluate`)

Evaluate a coding agent (`CodexAdapter`) on a generated or custom task in an isolated temporary Git clone, then run independent M9 verification and export unified JSON and Markdown reports:

```powershell
# Generate -> Verify -> Evaluate workflow
python -m repoforge.cli generate --repo . --count 3 --output ./output
python -m repoforge.cli verify --repo . --task-file ./output/tasks.json --no-execute
python -m repoforge.cli evaluate --repo . --task-file ./output/tasks.json --no-execute
```

Select a specific task from `tasks.json` or write to a custom `.json` path:

```powershell
python -m repoforge.cli evaluate --repo /path/to/git-repo --task-file ./output/tasks.json --task-id RF-12345678 --output ./output/eval.json --timeout 900 --verify-timeout 60
```

**CLI Arguments (`evaluate`):**
- `--repo` (required): Path to the target Git repository.
- `--task-file` (required): Path to a single-task JSON, task list JSON, or `tasks.json` report (prefers `generation.verified_tasks`, falling back to `generation.tasks`).
- `--task-id` (optional): Task ID to select when `--task-file` contains multiple tasks.
- `--output` (optional, default `./output/evaluation`): Output directory (`evaluation_report.json` + `evaluation_report.md`) or `.json` file path.
- `--timeout` (optional, default `900`): Codex execution timeout in seconds.
- `--verify-timeout` (optional, default `60`): M9 verification timeout in seconds.
- `--no-execute` (optional): Run static M9 verification without Docker sandbox test execution.

Exit codes: `0` when `overall_status` is `passed` or `requires_human_review`; `1` when `failed` or on invalid arguments/errors.

## Limitations

- Non-Python structural analysis uses regex and brace-matching heuristics rather than a full compiler AST; complex preprocessor macros, C++ templates, or dynamic module patterns may not be extracted.
- Function-scoped taint tracking in Python (`evidence_detector.py`) is an intra-function heuristic based on parameter naming conventions, not inter-procedural or path-sensitive dataflow analysis.
- Semantic similarity uses `difflib.SequenceMatcher` over normalized task text rather than neural embeddings.

## Contribution

1. Create a feature branch from `main`.
2. Install development dependencies with `python -m pip install -e ".[dev]"`.
3. Make focused changes with tests covering new behavior or regressions.
4. Ensure `ruff check .`, `ruff format --check .`, `mypy src/repoforge`, and `pytest -v` all pass before opening a pull request.
