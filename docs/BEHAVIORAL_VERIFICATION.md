# RepoForge AI — Independent Behavioral Verification & Security Model

## Overview

`repoforge.verification` provides an independent verification subsystem decoupled from task generation and quality scoring. It treats target repositories and generated task files as untrusted inputs.

## Verification Layers

1. **Schema Validation:** Validates tasks against `CodingTask` Pydantic schemas (preserving `evidence.target_symbol` and `base_commit`).
2. **Repository Evidence Validation (`verification_runner.py`):** Verifies file existence, repository boundary containment (blocking `..` traversal and symlink/NTFS-junction escapes resolving outside the repository root), and symbol resolution (`functions`, `classes`, `interfaces`, `structs`).
3. **Test Discovery (`test_discovery.py`):** Inspects manifests (`pyproject.toml`, `requirements.txt`, `package.json`, `go.mod`, `pom.xml`) for supported test runners (`pytest`, `unittest` adapting to `tests/`, `test/`, or root `test_*.py`, `npm test`, `go test`, `mvn test -o`). C/C++ execution is reported as `unsupported`.
4. **Command Allowlist (`command_policy.py`):**
   - Only explicitly allowlisted executables and subcommands are permitted (`pytest`, `python -m pytest`, `python -m unittest`, `npm test`, `go test`, `mvn test`).
   - Shell metacharacters (`;`, `|`, `&`, `$`, `` ` ``, `>`, `<`, `(`, `)`, `{`, `}`, `\`, newlines), code-execution flags (`-c`, `-e`, `--eval`, `--exec`), malformed Docker image references, and non-relative or `..` working directories are rejected.
5. **Docker-Only Isolated Execution (`sandbox.py`):**
   - Copies repository contents into a temporary workspace via `_copy_repo_safely()` without following symlinks or NTFS junctions (raising `ValueError` if any link escapes the repository root).
   - Runs inside `docker run --rm` with:
     - `--network none` (no outbound or inbound network access)
     - `--read-only` root filesystem with `--tmpfs /tmp:rw,noexec,nosuid,size=64m`
     - `--cap-drop ALL` and `--security-opt no-new-privileges`
     - `--user 65534:65534` (unprivileged nobody user)
     - Resource limits: `--cpus 1`, `--memory 512m`, `--pids-limit 64`
     - Read-only workspace mount (`:ro`)
   - Host environment variables, credentials, home directory, and Docker socket are never mounted or forwarded (`clean_env = {"PATH": ...}`).
   - Execution timeouts and interrupts clean up the named container (`docker rm -f`), and temporary workspaces are always removed.
   - `stdout` and `stderr` are capped at `16,000` characters and scrubbed for common secret patterns.
   - **No host fallback:** When Docker is unavailable or offline dependencies are missing, execution is reported as `StageStatus.SKIPPED` (`BehavioralStatus.NOT_EXECUTED`). Docker infrastructure exit codes (`125`, `126`) are reported as `StageStatus.ERROR` (`VerificationStatus.ERROR`, `BehavioralStatus.NOT_EXECUTED`), never as `BASELINE_TESTS_FAILED`.

## CLI Usage

```powershell
# Static + Docker-isolated verification
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --task-file output/tasks.json

# Static schema, evidence, and test discovery only
python -m repoforge.cli verify --repo benchmarks/fixtures/python_service --no-execute
```
