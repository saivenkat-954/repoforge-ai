# RepoForge AI — Technical Overview

## Core Subsystems

- **Scanner (`repoforge.scanner`):** Walks repositories while excluding virtual environments, VCS metadata, build artifacts, and vendor directories.
- **Intelligence (`repoforge.intelligence`):**
  - `ast_analyzer.py`: Python `ast` extraction (1 MB file cap).
  - `language_analyzer.py`: Heuristic structural extraction for JavaScript, TypeScript, Go, Java, C, and C++.
  - `framework_detector.py`: Manifest-driven detection for Python, JS/TS, Go, and Java frameworks.
  - `architecture.py`: Top-level directory layout inspection.
- **Task Generation (`repoforge.task_generation`):**
  - `context_builder.py`: Builds bounded source excerpts (`12,000` chars) and full-file references for analysis.
  - `evidence_detector.py`: Python AST + function-scoped taint analysis and conservative non-Python structural heuristics.
  - `task_generator.py`: Evidence-driven task synthesis with proportional category/file/symbol diversity balancing.
  - `diversity.py` & `difficulty.py`: Canonical full-task similarity and explainable difficulty heuristics.
- **Validation & Scoring (`repoforge.validator`, `repoforge.scorer`):** Independent verification of schemas, relative paths, specificity, and duplicates, paired with verified-only quality metrics.
- **Benchmarking (`repoforge.benchmarking`):** Reproducible suite runner, 7-dimension evaluation rubric, file-only baseline comparison, and JSON/CSV/Markdown reporting.
- **Verification (`repoforge.verification`):** Independent static schema/evidence/symlink/symbol validation, manifest-based test discovery, strict command allowlist (`command_policy.py`), and hardened Docker sandbox execution (`DockerSandboxProvider`) with explicit `skipped`/`requires_human_review` reporting.
- **Agent Evaluation (`repoforge.agents`, `repoforge.evaluation`, `repoforge.cli evaluate`):** Provider-neutral `AgentAdapter` interface, `RepositoryWorkspace` isolated temporary Git clones, `CodexAdapter` (`codex exec --sandbox workspace-write --json`), and `evaluate_task()` combining agent execution with M9 verification into `AgentEvaluationReport` (`task_correctness_status`, `changed_files`, context-aware `human_review_note`, and JSON/Markdown exports).
