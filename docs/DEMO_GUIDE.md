# RepoForge AI — Hackathon Demo Guide & Presentation Outline

## 5–7 Minute Live Demo Script

### Step 1: Show Multi-Language Benchmark Suite (1 min)
```powershell
python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4
```
Expected output: `6` repositories evaluated across `C, C++, Go, Java, JavaScript, Python, TypeScript`, `15` generated / `15` verified (`100.0%` success rate), `Mean verified avg: 97.33`, `Warnings: 1` (malformed `broken.js` surfaced transparently).

### Step 2: Single-Repository Deep Dive (2 min)
```powershell
python -m repoforge.cli generate --repo benchmarks/fixtures/python_service --count 3 --output ./output
```
Point out:
- Python AST intelligence (`FastAPI`, `Pytest`, `@app.get("/orders")`, nested loops in `match_orders`, function-scoped untrusted path in `export_invoice`, `# TODO`).
- Verified-only quality score, category distribution, and generated `tasks.json` + `report.md`.

### Step 3: Non-Python & Polyglot Warning Transparency (2 min)
```powershell
python -m repoforge.cli generate --repo benchmarks/fixtures/polyglot_mixed --count 3 --output ./output/polyglot
```
Point out:
- Exit code `2` (`completed_with_warnings`) because `broken.js` has unbalanced braces, while `worker.py` and `dispatcher.ts` still produce verified tasks.

### Step 4: Independent Verification, Agent Evaluation & Quality Gates (2 min)
```powershell
python -m repoforge.cli generate --repo . --count 3 --output ./output
python -m repoforge.cli verify --repo . --task-file ./output/tasks.json --no-execute
python -m repoforge.cli evaluate --repo . --task-file ./output/tasks.json --no-execute --output ./output/evaluation
python -m pytest -v
python -m ruff check .
python -m mypy src/repoforge
```
Point out:
- **Generate → Verify → Evaluate** runs end-to-end from the CLI (`repoforge generate`, `repoforge verify`, `repoforge evaluate`).
- `repoforge evaluate` clones the repository into an isolated temporary workspace, runs `CodexAdapter`, captures `changed_files` and `patch`, runs M9 verification, and exports `evaluation_report.json` + `evaluation_report.md` with explicit `task_correctness_status` and `human_review_required=True` (exit code `0` for `passed`/`requires_human_review`, `1` for `failed`).

---

## Hackathon Presentation Outline

1. **Problem:** Evaluating coding agents and onboarding developers requires realistic, repository-grounded coding tasks, not generic prompts.
2. **Why Existing Approaches Fall Short:** Manual task authoring is slow; ungrounded LLM prompts hallucinate files/symbols and repeat boilerplate.
3. **RepoForge AI Solution:** Deterministic, repository-aware Coding Task Factory with independent validation and verified-only quality scoring.
4. **Architecture & Workflow:** Scanner -> Intelligence -> Context Builder -> Evidence Detector -> Task Generator -> Validator -> Quality Scorer -> Exporter.
5. **Repository-Aware Intelligence:** Full Python AST (with function-scoped taint tracking) + conservative structural analysis for JS/TS/Go/Java/C/C++.
6. **Multi-Language Support:** 7 language groups + dependency manifest detection (`requirements.txt`, `pyproject.toml`, `package.json`, `go.mod`, `pom.xml`, `build.gradle`).
7. **Task Quality & Validation:** 6-dimension weighted scoring, batch semantic originality penalty, and strict path/schema/duplicate validation.
8. **Actual Benchmark Results:** `6` fixtures, `7` languages, `15/15` verified (`100.0%`), `97.33` mean verified quality score, `0.094s` total median runtime.
9. **Limitations & Roadmap:** Heuristic non-Python parsing and `SequenceMatcher` similarity today; deeper tree-sitter ASTs and optional LLM-assisted refinement as future work.
10. **Impact & Conclusion:** Reproducible, auditable, offline-capable coding task generation ready for AI evaluation pipelines.
