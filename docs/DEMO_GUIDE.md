# RepoForge AI — Demo Guide

## Executable 5-Minute Walkthrough

### 1. Run Multi-Language Benchmark Suite
```powershell
python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4
```
Expected result: `6` fixture repositories across `C, C++, Go, Java, JavaScript, Python, TypeScript`, `15/15` verified (`100.0%`), `1` unsupported-analysis warning (`polyglot_mixed/broken.js`).

### 2. Generate Feature-Filtered Tasks on a Repository
```powershell
python -m repoforge.cli generate --repo benchmarks/fixtures/python_service --count 3 --output ./output
python -m repoforge.cli generate --repo . --count 5 --category feature --output ./output/features
```
Inspect `./output/tasks.json` and `./output/report.md` for `base_commit`, `evidence.target_symbol`, verified-only quality scores, and rejected-task diagnostics.

### 3. Run Independent Verification (`verify`)
```powershell
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --task-file ./output/tasks.json
python -m repoforge.cli verify --repo . --task-file ./output/features/tasks.json --no-execute
```
When Docker is available, RepoForge runs discovered tests inside `--network none` containers and never falls back to host execution.

### 4. Run Agent Evaluation (`evaluate`) & Quality Gates
```powershell
python -m repoforge.cli evaluate --repo . --task-file ./output/features/tasks.json --no-execute --output ./output/evaluation
python -m pytest -v
python -m ruff check src tests examples benchmarks
python -m ruff format --check src tests examples benchmarks
python -m mypy src/repoforge
```
