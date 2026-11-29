# RepoForge AI — Verification Security Model

## Threat Model & Controls

`repoforge.verification` treats target repositories and generated task files as untrusted inputs.

### 1. Command Allowlist (`command_policy.py`)
- Only explicitly allowlisted executables and subcommands are permitted (`pytest`, `python -m pytest`, `python -m unittest`, `npm test`, `go test`, `mvn test`).
- Shell metacharacters (`;`, `|`, `&`, `$`, `` ` ``, `>`, `<`, `(`, `)`, `{`, `}`, `\`, newlines) and code-execution flags (`-c`, `-e`, `--eval`, `--exec`) are rejected.
- Working directories must be relative to the repository root without `..` traversal.

### 2. Symlink & Path Containment (`verification_runner.py`, `sandbox.py`)
- `relevant_files` are checked for path traversal and symlink escapes resolving outside the repository root.
- `_copy_repo_safely()` copies repository contents into a temporary workspace without following symlinks and raises `ValueError` if any symlink targets outside the repository.

### 3. Docker Container Hardening (`DockerSandboxProvider`)
- `--network none` (no outbound/inbound network access)
- `--read-only` root filesystem with `--tmpfs /tmp:rw,noexec,nosuid,size=64m`
- `--cap-drop ALL` and `--security-opt no-new-privileges`
- `--user 65534:65534` (unprivileged nobody user)
- Resource limits: `--cpus 1`, `--memory 512m`, `--pids-limit 64`
- Host environment variables, credentials, home directory, and Docker socket are never mounted or forwarded.
- Execution timeouts kill the container (`docker rm -f`), and temporary workspaces are always cleaned up.
- `stdout` and `stderr` are capped at `16,000` characters and scrubbed for common secret patterns.
- No unsafe host fallback: if Docker is unavailable, execution is reported as `blocked`.
