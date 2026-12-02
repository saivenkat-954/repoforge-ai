# RepoForge AI

Deterministic, repository-aware coding task factory, independent Docker verification engine, and AI coding-agent evaluation platform.

## Overview & Problem Solved

Evaluating coding agents and onboarding engineers requires realistic, verifiable coding tasks grounded in real repository code—not generic prompts disconnected from the codebase. RepoForge AI:

1. Scans and analyzes local multi-language repositories without requiring external LLM APIs for task generation.
2. Extracts structural symbols, dependency manifests, and actionable engineering signals (`feature`, `bug_fix`, `refactoring`, `api`, `security`, `performance`).
3. Generates schema-validated, deduplicated coding tasks with `base_commit` and `evidence.target_symbol` provenance.
4. Independently verifies repositories and tasks using static checks and hardened Docker-only test execution (`--network none`), never falling back to host execution for untrusted code.
5. Evaluates coding agents (`CodexAdapter`) inside isolated temporary Git clones with baseline-aware patch capture and unified JSON/Markdown reporting.

## Architecture Overview

```text
Repository Input
  -> Scanner (scanner.py, intelligence/file_discovery.py)
  -> Repository Intelligence (analyzer.py, intelligence/ast_analyzer.py, language_analyzer.py, framework_detector.py, api_analyzer.py)
  -> Context Builder & Evidence Detection (task_generation/context_builder.py, evidence_detector.py)
  -> Task Generation, Diversity & Difficulty (task_generation/task_generator.py, diversity.py, difficulty.py)
  -> Validation & Verified-Only Scoring (validator.py, scorer.py)
  -> Independent Verification (verification/test_discovery.py, command_policy.py, sandbox.py, verification_runner.py)
  -> Agent Evaluation & Reporting (agents/, evaluation.py, exporter.py, cli.py)
```

For full architectural details and the 7-dimension evaluation rubric, see [docs/TECHNICAL_OVERVIEW.md](docs/TECHNICAL_OVERVIEW.md).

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

## Technology Stack

- **Runtime:** Python >= 3.11, `pydantic>=2.0`
- **Verification Sandbox:** Docker (`--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 65534:65534`)
- **Quality & Testing:** `pytest>=8.0`, `ruff>=0.8`, `mypy>=1.11`
- **CI:** GitHub Actions (`.github/workflows/ci.yml`)

## Installation

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

```bash
# Linux / macOS
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## CLI Usage

```powershell
# 1. Generate coding tasks (optionally filtered to a single category)
python -m repoforge.cli generate --repo benchmarks/fixtures/python_service --count 5 --output ./output
python -m repoforge.cli generate --repo /path/to/git-repo --count 5 --category feature --output ./output

# 2. Run multi-language benchmark suite
python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4

# 3. Run independent verification (Docker-only behavioral execution, or --no-execute for static checks)
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --task-file ./output/tasks.json
python -m repoforge.cli verify --repo . --no-execute

# 4. Evaluate a coding agent in an isolated temporary Git clone
python -m repoforge.cli evaluate --repo /path/to/git-repo --task-file ./output/tasks.json --no-execute --output ./output/evaluation
```

See [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) for an executable step-by-step walkthrough and [docs/BEHAVIORAL_VERIFICATION.md](docs/BEHAVIORAL_VERIFICATION.md) for Docker sandbox and security details.

## Actual Benchmark Results (`bench-6c9e0d69`)

Measured across 6 fixture repositories (`benchmarks/fixtures/`) covering all 7 supported languages with 3 repetitions (`benchmarks/results/benchmark_report.md`):

- **Tasks generated / verified / rejected:** `15 / 15 / 0` (`100.0%` verification success rate)
- **Mean verified quality score:** `97.33`
- **Mean semantic diversity score:** `55.84`
- **Unsupported analysis warnings:** `1` (`polyglot_mixed/broken.js` unbalanced braces surfaced transparently)
- **Total wall-clock duration:** `0.106424s`

## Hackathon Deliverables (`outputs/`)

- **Distributable Archive:** [outputs/repoforge-ai-submission.zip](outputs/repoforge-ai-submission.zip)
- **Authoritative Bundle:** [outputs/submission-bundle/README.md](outputs/submission-bundle/README.md)
  - `outputs/submission-bundle/tasks/`: 5 validated Harbor `0.25.0` Click feature task packages (`click-iter-params-dedupe`, `click-paramtype-describe`, `click-open-url-dry-run`, `click-bytesiocopy-stats`, `click-completionitem-to-dict`)
  - `outputs/submission-bundle/evidence/`: 10 NOP (`0.0`) and Oracle (`1.0`) evaluation records

## Testing & Quality Checks

```powershell
python -m pytest -v
python -m ruff check src tests examples benchmarks
python -m ruff format --check src tests examples benchmarks
python -m mypy src/repoforge
```
