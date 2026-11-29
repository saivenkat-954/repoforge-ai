# RepoForge AI — Independent Behavioral Verification

## Overview

`repoforge.verification` provides an independent verification subsystem decoupled from task generation and quality scoring.

## Verification Layers

1. **Schema Validation:** Validates generated tasks against `CodingTask` Pydantic schemas.
2. **Repository Evidence Validation:** Verifies file existence, repository boundary containment, symlink escape protection, and symbol resolution (`functions`, `classes`, `interfaces`, `structs`).
3. **Test Discovery:** Inspects repository manifests (`pyproject.toml`, `requirements.txt`, `package.json`, `go.mod`, `pom.xml`) for supported test runners (`pytest`, `unittest`, `npm test`, `go test`, `mvn test -o`). C/C++ execution is reported as `unsupported` unless a safe runner is configured.
4. **Isolated Behavioral Execution:** Executes approved commands inside a hardened Docker container (`DockerSandboxProvider`). If Docker is unavailable, execution is reported as `blocked`—RepoForge **never** falls back to unsafe host execution.
5. **Behavioral Assessment:** Clearly separates:
   - **Structural validity** (`schema_valid`, `evidence_valid`)
   - **Baseline repository test execution** (`baseline_tests_passed` / `baseline_tests_failed`)
   - **Task-level behavioral verification** (`requires_human_review`, because natural-language acceptance criteria are not executable tests)

## CLI Usage

```powershell
# Static + sandboxed verification
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --task-file output/tasks.json

# Static schema, evidence, and test discovery only
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --no-execute
```

## Docker Prerequisites & Limitations

- Docker Desktop / Docker Engine must be running on the host for isolated execution.
- Network access is disabled (`--network none`), so dependencies must be pre-cached in the container image or repository; missing dependencies produce `execution_status="blocked"`.
- Passing baseline repository tests does not prove that a generated coding task's new requirements are satisfied.
