import subprocess
from pathlib import Path

import pytest

from repoforge.agents.workspace import (
    InvalidPatchError,
    InvalidRepositoryError,
    RepositoryWorkspace,
)


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "hello.txt").write_text("before\n")
    _git(repo, "add", "hello.txt")
    _git(repo, "commit", "-qm", "initial")
    return repo


def _patch(path: str = "hello.txt", before: str = "before", after: str = "after") -> str:
    return f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{before}\n+{after}\n"


def test_workspace_isolated_and_records_baseline(repository: Path):
    original = (repository / "hello.txt").read_text()
    baseline = _git(repository, "rev-parse", "HEAD")
    workspace = RepositoryWorkspace(repository)
    try:
        assert workspace.path != repository
        assert workspace.baseline_commit == baseline
        (workspace.path / "hello.txt").write_text("workspace\n")
        assert (repository / "hello.txt").read_text() == original
    finally:
        workspace.cleanup()
    assert not workspace.path.exists()


def test_valid_patch_applies_only_to_workspace(repository: Path):
    with RepositoryWorkspace(repository) as workspace:
        workspace.apply_patch(_patch())
        assert (workspace.path / "hello.txt").read_text() == "after\n"
        assert (repository / "hello.txt").read_text() == "before\n"
    assert not workspace.path.exists()


def test_inherited_git_work_tree_cannot_redirect_patch(
    repository: Path, tmp_path: Path, monkeypatch
):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hello.txt").write_text("before\n")
    with RepositoryWorkspace(repository) as workspace:
        monkeypatch.setenv("GIT_WORK_TREE", str(outside))
        workspace.apply_patch(_patch())
        assert (workspace.path / "hello.txt").read_text() == "after\n"
        assert (outside / "hello.txt").read_text() == "before\n"


@pytest.mark.parametrize("path", [".git/config", ".git/index", ".GIT/config"])
def test_rejects_git_metadata_paths_before_applying(
    repository: Path, path: str, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def unexpected_git_apply(*args, **kwargs):
            pytest.fail("git apply must not run for a Git metadata patch")

        monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_git_apply)
        with pytest.raises(InvalidPatchError, match="metadata"):
            workspace.apply_patch(_patch(path, "before", "after"))
    finally:
        # Restore subprocess.run before cleanup invokes Git-independent code.
        monkeypatch.undo()
        workspace.cleanup()


def test_rejects_git_diff_metadata_paths(repository: Path):
    patch = "diff --git a/.git/config b/.git/config\n"
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError, match="metadata"):
            workspace.apply_patch(patch)


@pytest.mark.parametrize(
    "metadata",
    [
        "rename from ../outside.txt",
        "rename to C:/outside.txt",
        "copy from .git/config",
        "copy to //server/share/file.txt",
    ],
)
def test_rejects_rename_and_copy_metadata_before_applying(
    repository: Path, metadata: str, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def unexpected_git_apply(*args, **kwargs):
            pytest.fail("git apply must not run for a rename or copy patch")

        monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_git_apply)
        patch = f"diff --git a/hello.txt b/hello.txt\n{metadata}\n"
        with pytest.raises(InvalidPatchError, match="rename and copy"):
            workspace.apply_patch(patch)
    finally:
        monkeypatch.undo()
        workspace.cleanup()


@pytest.mark.parametrize(
    "path",
    [
        ".git /config",
        ".git./config",
        ".GIT /config",
        "folder /file.txt",
        "folder./file.txt",
    ],
)
def test_rejects_windows_normalized_components_before_applying(
    repository: Path, path: str, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def unexpected_git_apply(*args, **kwargs):
            pytest.fail("git apply must not run for an ambiguous Windows path")

        monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_git_apply)
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(_patch(path))
    finally:
        monkeypatch.undo()
        workspace.cleanup()


@pytest.mark.parametrize(
    "path",
    ["CON", "con.txt", "PRN.log", "AUX.data", "NUL", "COM1", "com9.txt", "LPT1.csv", "lpt9"],
)
def test_rejects_windows_reserved_device_names_before_applying(
    repository: Path, path: str, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def unexpected_git_apply(*args, **kwargs):
            pytest.fail("git apply must not run for a reserved Windows device name")

        monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_git_apply)
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(_patch(path))
    finally:
        monkeypatch.undo()
        workspace.cleanup()


def test_valid_nested_repository_path_still_applies(repository: Path):
    (repository / "src").mkdir()
    (repository / "src" / "module.txt").write_text("before\n")
    _git(repository, "add", "src/module.txt")
    _git(repository, "commit", "-qm", "add nested file")
    with RepositoryWorkspace(repository) as workspace:
        workspace.apply_patch(_patch("src/module.txt"))
        assert (workspace.path / "src" / "module.txt").read_text() == "after\n"


@pytest.mark.parametrize("path", ["C:/outside.txt", "//server/share/file.txt"])
def test_rejects_windows_absolute_paths(repository: Path, path: str):
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(_patch(path))


def test_applies_valid_quoted_patch_paths(repository: Path):
    patch = '--- "a/hello.txt"\n+++ "b/hello.txt"\n@@ -1 +1 @@\n-before\n+after\n'
    with RepositoryWorkspace(repository) as workspace:
        workspace.apply_patch(patch)
        assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "after\n"


@pytest.mark.parametrize(
    "quoted_path",
    [
        '"a/../escape.txt"',
        '"a/.git/config"',
        '"a/CON.txt"',
        r'"a/dir\\file.txt"',
        r'"a/bad\q.txt"',
        '"a/unterminated.txt',
        r'"a/\377.txt"',
    ],
)
def test_rejects_malicious_or_malformed_quoted_patch_paths(repository: Path, quoted_path: str):
    patch = f"--- {quoted_path}\n+++ {quoted_path}\n@@ -1 +1 @@\n-before\n+after\n"
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(patch)


def test_rejects_malformed_unified_diff(repository: Path):
    malformed = "--- a/hello.txt\n+++ b/hello.txt\nthis is not a hunk\n"
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(malformed)


@pytest.mark.parametrize("path", ["/tmp/escape", "../escape", "dir/../../escape"])
def test_rejects_absolute_and_traversal_paths(repository: Path, path: str):
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(_patch(path))


def test_rejects_symlink_escape(repository: Path, tmp_path: Path):
    outside = tmp_path / "outside.txt"
    outside.write_text("safe\n")
    try:
        (repository / "link.txt").symlink_to(outside)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlink creation requires Windows Developer Mode or elevation")
        raise
    _git(repository, "add", "link.txt")
    _git(repository, "commit", "-qm", "symlink")
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError, match="symlink"):
            workspace.apply_patch(_patch("link.txt", "safe", "changed"))
    assert outside.read_text() == "safe\n"


def test_failed_patch_still_cleans_up(repository: Path):
    workspace = RepositoryWorkspace(repository)
    location = workspace.path
    with pytest.raises(InvalidPatchError):
        with workspace:
            workspace.apply_patch("not a diff")
    assert not location.exists()


def test_invalid_repository_is_rejected(tmp_path: Path):
    invalid_path = tmp_path / "not-a-repository"
    invalid_path.write_text("no git metadata")
    with pytest.raises(InvalidRepositoryError):
        RepositoryWorkspace(invalid_path)


def test_cleanup_removes_readonly_files(repository: Path):
    import os
    import stat

    workspace = RepositoryWorkspace(repository)
    location = workspace.path
    cache_dir = location / ".pytest_cache"
    cache_dir.mkdir()
    readonly_file = cache_dir / "README.md"
    readonly_file.write_text("cached\n", encoding="utf-8")
    os.chmod(readonly_file, stat.S_IREAD)

    workspace.cleanup()
    assert not location.exists()


def test_cleanup_raises_workspace_cleanup_error_on_unrecoverable_permission_error(
    repository: Path, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceCleanupError

    workspace = RepositoryWorkspace(repository)
    try:

        def fail_rmtree(*args, **kwargs):
            raise PermissionError("Access is denied")

        monkeypatch.setattr(workspace_module.shutil, "rmtree", fail_rmtree)
        with pytest.raises(WorkspaceCleanupError, match="Access is denied"):
            workspace.cleanup()
    finally:
        monkeypatch.undo()
        workspace.cleanup()


@pytest.mark.parametrize(
    ("args", "cwd"),
    [
        ([], None),
        ("status", None),
        (("status",), None),
        (["status", 123], None),
        (["status\x00"], None),
        (["--version"], "not-a-path"),
        (["--version"], Path("bad\x00dir")),
    ],
)
def test_run_git_rejects_malformed_inputs_before_subprocess(
    args, cwd, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceError, _run_git

    def unexpected_run(*run_args, **run_kwargs):
        pytest.fail("subprocess.run must not be called for malformed _run_git inputs")

    monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_run)
    with pytest.raises(WorkspaceError):
        _run_git(args, cwd=cwd)


def test_run_git_executes_valid_git_version():
    from repoforge.agents.workspace import _run_git

    output = _run_git(["--version"])
    assert "git version" in output.lower()


@pytest.mark.parametrize(
    "mode_line",
    [
        "new mode 120000",
        "new file mode 120000",
        "old mode 120000",
        "deleted file mode 120000",
        "index abc1234..def5678 120000",
    ],
)
def test_rejects_symlink_mode_variants_before_applying(
    repository: Path, mode_line: str, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def unexpected_git_apply(*args, **kwargs):
            pytest.fail("git apply must not run for a symlink mode patch")

        monkeypatch.setattr(workspace_module.subprocess, "run", unexpected_git_apply)
        patch = (
            "diff --git a/hello.txt b/hello.txt\n"
            f"{mode_line}\n"
            "--- a/hello.txt\n"
            "+++ b/hello.txt\n"
            "@@ -1 +1 @@\n"
            "-before\n"
            "+after\n"
        )
        with pytest.raises(InvalidPatchError, match="Symlink"):
            workspace.apply_patch(patch)
    finally:
        monkeypatch.undo()
        workspace.cleanup()


def test_run_git_timeout_raises_workspace_error(monkeypatch: pytest.MonkeyPatch):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceError, _run_git

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["git", "status"], timeout=1)

    monkeypatch.setattr(workspace_module.subprocess, "run", raise_timeout)
    with pytest.raises(WorkspaceError, match="timed out"):
        _run_git(["status"], timeout=1)


def test_apply_patch_timeout_raises_invalid_patch_error(
    repository: Path, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module

    workspace = RepositoryWorkspace(repository)
    try:

        def raise_timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=["git", "apply"], timeout=60)

        monkeypatch.setattr(workspace_module.subprocess, "run", raise_timeout)
        with pytest.raises(InvalidPatchError, match="timed out"):
            workspace.apply_patch(_patch())
    finally:
        monkeypatch.undo()
        workspace.cleanup()


def test_init_cleans_temp_dir_when_clone_or_checkout_fails(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceError

    created_temp = tmp_path / "agent_temp"
    created_temp.mkdir()
    monkeypatch.setattr(workspace_module.tempfile, "mkdtemp", lambda prefix="": str(created_temp))

    real_run_git = workspace_module._run_git

    def fail_on_checkout(args, **kwargs):
        if args and args[0] == "checkout":
            raise WorkspaceError("checkout failed")
        return real_run_git(args, **kwargs)

    monkeypatch.setattr(workspace_module, "_run_git", fail_on_checkout)
    with pytest.raises(WorkspaceError, match="checkout failed"):
        RepositoryWorkspace(repository)
    assert not created_temp.exists()


def test_init_preserves_original_error_when_cleanup_also_fails(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import shutil

    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceCleanupError, WorkspaceError

    created_temp = tmp_path / "agent_temp_cleanup_fail"
    created_temp.mkdir()
    monkeypatch.setattr(workspace_module.tempfile, "mkdtemp", lambda prefix="": str(created_temp))

    real_run_git = workspace_module._run_git

    def fail_on_clone(args, **kwargs):
        if args and args[0] == "clone":
            raise WorkspaceError("clone boom")
        return real_run_git(args, **kwargs)

    def fail_cleanup(self):
        raise WorkspaceCleanupError("cleanup also failed")

    monkeypatch.setattr(workspace_module, "_run_git", fail_on_clone)
    monkeypatch.setattr(RepositoryWorkspace, "cleanup", fail_cleanup)

    try:
        with pytest.raises(WorkspaceError, match="clone boom"):
            RepositoryWorkspace(repository)
    finally:
        monkeypatch.undo()
        if created_temp.exists():
            shutil.rmtree(created_temp, ignore_errors=True)


def test_empty_git_repository_without_head_raises_invalid_repository_error(tmp_path: Path):
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    _git(empty_repo, "init", "-q")

    with pytest.raises(InvalidRepositoryError):
        RepositoryWorkspace(empty_repo)


def test_cleanup_is_idempotent(repository: Path):
    workspace = RepositoryWorkspace(repository)
    location = workspace.path
    workspace.cleanup()
    assert not location.exists()
    workspace.cleanup()
    assert not location.exists()


def test_cleanup_retry_readonly_does_not_chmod_symlinks(
    repository: Path, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceCleanupError

    workspace = RepositoryWorkspace(repository)
    fake_link = workspace.path / "symlink_entry"

    try:

        def forbid_chmod(*args, **kwargs):
            pytest.fail("os.chmod must not be called on a symlink")

        monkeypatch.setattr(workspace_module.os, "chmod", forbid_chmod)
        monkeypatch.setattr(Path, "is_symlink", lambda self: self == fake_link)

        def fake_rmtree(path, **kwargs):
            err = PermissionError("Access is denied")
            if "onexc" in kwargs:
                kwargs["onexc"](lambda _p: None, str(fake_link), err)
            elif "onerror" in kwargs:
                kwargs["onerror"](lambda _p: None, str(fake_link), (PermissionError, err, None))
            raise err

        monkeypatch.setattr(workspace_module.shutil, "rmtree", fake_rmtree)
        with pytest.raises(WorkspaceCleanupError, match="Access is denied"):
            workspace.cleanup()
    finally:
        monkeypatch.undo()
        workspace.cleanup()


def test_workspace_path_is_resolved(repository: Path):
    with RepositoryWorkspace(repository) as workspace:
        assert workspace.path == workspace.path.resolve()


# ---------------------------------------------------------------------------
# M13.4.1 Regression tests — Git Env Allowlist & Hardened Repo Config
# ---------------------------------------------------------------------------


def test_git_environment_allowlists_vars_and_drops_secrets_and_git_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from repoforge.agents.workspace import _git_environment

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_value")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.fsmonitor=evil'")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_EXEC_PATH", str(tmp_path / "evil-exec"))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "evil-diff")
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil-ssh")
    monkeypatch.setenv("GIT_ASKPASS", "evil-askpass")
    monkeypatch.setenv("GIT_PAGER", "evil-pager")

    env = _git_environment(tmp_path)
    for forbidden in (
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_EXEC_PATH",
        "GIT_EXTERNAL_DIFF",
        "GIT_SSH_COMMAND",
        "GIT_ASKPASS",
        "GIT_PAGER",
    ):
        assert forbidden not in env
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_WORK_TREE"] == str(tmp_path.resolve())


def test_workspace_blocks_malicious_fsmonitor_and_hooks_in_repo_config(
    repository: Path, tmp_path: Path
):
    """C-1: RepositoryWorkspace clone, checkout, and apply_patch ignore local fsmonitor/hooks."""
    import sys

    marker = tmp_path / "workspace_pwned.txt"
    py_exe = sys.executable.replace("\\", "/")
    cmd = f"{py_exe} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('1')\""
    _git(repository, "config", "core.fsmonitor", cmd)

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    (hooks_dir / "post-checkout").write_text(f"#!/bin/sh\n{cmd}\n", encoding="utf-8")
    _git(repository, "config", "core.hooksPath", str(hooks_dir))

    with RepositoryWorkspace(repository) as workspace:
        _git(workspace.path, "config", "core.fsmonitor", cmd)
        _git(workspace.path, "config", "diff.external", f"{cmd} #")
        workspace.apply_patch(_patch())
        assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "after\n"

    assert not marker.exists()


def test_hardened_git_config_and_env_disable_external_diff_and_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """M13.4.1.1 Finding 3: diff.external= is empty and system/global attributes are disabled."""
    import os

    from repoforge.agents.workspace import _HARDENED_GIT_CONFIG_ARGS, _git_environment

    assert "diff.external=" in _HARDENED_GIT_CONFIG_ARGS
    assert "diff.external=false" not in _HARDENED_GIT_CONFIG_ARGS
    assert f"core.attributesFile={os.devnull}" in _HARDENED_GIT_CONFIG_ARGS
    assert "core.pager=cat" in _HARDENED_GIT_CONFIG_ARGS

    env = _git_environment(tmp_path)
    assert env["GIT_ATTR_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull


def test_workspace_blocks_malicious_git_filters_during_apply_patch(
    repository: Path, tmp_path: Path
):
    """M13.4.1.1 Finding 1: filter.<name>.clean/smudge/process never run during apply_patch."""
    import sys

    marker = tmp_path / "apply_filter_pwned.txt"
    py_exe = sys.executable.replace("\\", "/")
    cmd = f"{py_exe} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('1')\""

    with RepositoryWorkspace(repository) as workspace:
        for kind in ("clean", "smudge", "process"):
            _git(workspace.path, "config", f"filter.evil.{kind}", cmd)
        _git(workspace.path, "config", "filter.evil.required", "true")
        (workspace.path / ".gitattributes").write_text("*.txt filter=evil\n", encoding="utf-8")
        workspace.apply_patch(_patch())
        assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "after\n"

    assert not marker.exists()


def test_cleanup_removes_ordinary_nested_directories_and_missing_path(repository: Path):
    import shutil

    workspace = RepositoryWorkspace(repository)
    nested = workspace.path / "nested" / "deep"
    nested.mkdir(parents=True)
    (nested / "item.txt").write_text("data\n", encoding="utf-8")

    workspace.cleanup()
    assert not workspace.path.exists()

    # Missing temp directory on a fresh cleanup call must not raise.
    workspace2 = RepositoryWorkspace(repository)
    shutil.rmtree(workspace2._temp_dir, ignore_errors=True)
    workspace2.cleanup()
    assert not workspace2.path.exists()


def test_cleanup_removes_symlink_without_deleting_external_target(repository: Path, tmp_path: Path):
    outside = tmp_path / "outside_symlink_target"
    outside.mkdir()
    victim = outside / "keep_me.txt"
    victim.write_text("important\n", encoding="utf-8")

    workspace = RepositoryWorkspace(repository)
    try:
        try:
            (workspace.path / "ext_link").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("Symlink creation requires Windows Developer Mode or elevation")
            raise

        workspace.cleanup()
        assert not workspace.path.exists()
        assert victim.read_text(encoding="utf-8") == "important\n"
    finally:
        if workspace.path.exists():
            workspace.cleanup()


def test_cleanup_removes_ntfs_junction_without_deleting_external_target(
    repository: Path, tmp_path: Path
):
    import os

    if os.name != "nt":
        pytest.skip("NTFS junctions are Windows-specific")

    import _winapi

    outside = tmp_path / "outside_junction_target"
    outside.mkdir()
    victim = outside / "keep_me.txt"
    victim.write_text("must survive\n", encoding="utf-8")

    workspace = RepositoryWorkspace(repository)
    junction = workspace.path / "ext_junction"
    try:
        try:
            _winapi.CreateJunction(str(outside), str(junction))
        except OSError as exc:
            pytest.skip(f"NTFS junction creation unavailable: {exc}")

        workspace.cleanup()
        assert not workspace.path.exists()
        assert victim.read_text(encoding="utf-8") == "must survive\n"
    finally:
        if workspace.path.exists():
            if junction.exists():
                os.rmdir(junction)
            workspace.cleanup()


def test_cleanup_preserves_original_exception_chain(
    repository: Path, monkeypatch: pytest.MonkeyPatch
):
    import repoforge.agents.workspace as workspace_module
    from repoforge.agents.workspace import WorkspaceCleanupError

    workspace = RepositoryWorkspace(repository)
    root_cause = PermissionError("Simulated locked directory")
    try:

        def fail_rmtree(_path, **_kwargs):
            raise root_cause

        monkeypatch.setattr(workspace_module.shutil, "rmtree", fail_rmtree)
        with pytest.raises(WorkspaceCleanupError) as exc_info:
            workspace.cleanup()
        assert exc_info.value.__cause__ is root_cause
    finally:
        monkeypatch.undo()
        workspace.cleanup()


def test_apply_patch_rejects_external_ntfs_junction_and_git_alias_junction(
    repository: Path, tmp_path: Path
):
    import os

    if os.name != "nt":
        pytest.skip("NTFS junctions are Windows-specific")

    import _winapi

    outside = tmp_path / "outside_patch_target"
    outside.mkdir()

    with RepositoryWorkspace(repository) as workspace:
        ext_junction = workspace.path / "ext_dir"
        git_alias = workspace.path / "git_alias"
        try:
            _winapi.CreateJunction(str(outside), str(ext_junction))
            _winapi.CreateJunction(str(workspace.path / ".git"), str(git_alias))
        except OSError as exc:
            pytest.skip(f"NTFS junction creation unavailable: {exc}")

        ext_patch = (
            "diff --git a/ext_dir/pwned.txt b/ext_dir/pwned.txt\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/ext_dir/pwned.txt\n"
            "@@ -0,0 +1 @@\n"
            "+pwned\n"
        )
        with pytest.raises(InvalidPatchError, match="junction|symlink"):
            workspace.apply_patch(ext_patch)

        git_patch = (
            "diff --git a/git_alias/config b/git_alias/config\n"
            "--- a/git_alias/config\n"
            "+++ b/git_alias/config\n"
            "@@ -1 +1 @@\n"
            "-x\n"
            "+y\n"
        )
        with pytest.raises(InvalidPatchError, match="junction|symlink|Git metadata"):
            workspace.apply_patch(git_patch)


def test_applies_unicode_c_quoted_and_spaced_paths(repository: Path):
    # Test C-quoted UTF-8 octal path ("café.txt" -> \303\251) and unquoted spaced path.
    patch = (
        'diff --git "a/caf\\303\\251.txt" "b/caf\\303\\251.txt"\n'
        "new file mode 100644\n"
        "--- /dev/null\n"
        '+++ "b/caf\\303\\251.txt"\n'
        "@@ -0,0 +1 @@\n"
        "+coffee\n"
        "diff --git a/my dir/my file.txt b/my dir/my file.txt\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/my dir/my file.txt\n"
        "@@ -0,0 +1 @@\n"
        "+spaced\n"
    )
    with RepositoryWorkspace(repository) as workspace:
        workspace.apply_patch(patch)
        assert (workspace.path / "café.txt").read_text(encoding="utf-8") == "coffee\n"
        assert (workspace.path / "my dir" / "my file.txt").read_text(encoding="utf-8") == "spaced\n"


@pytest.mark.parametrize(
    "mode_line,expected_match",
    [
        ("new file mode 0120000", "Symlink"),
        ("index abc1234..def5678 0120000", "Symlink"),
        ("new file mode 160000", "Gitlink"),
        ("deleted file mode 160000", "Gitlink"),
        ("old mode 160000", "Gitlink"),
        ("new mode 0160000", "Gitlink"),
        ("index abc1234..def5678 160000", "Gitlink"),
        ("new file mode 100777", "Unsupported file mode"),
    ],
)
def test_rejects_leading_zero_symlink_gitlink_and_unsupported_modes(
    repository: Path, mode_line: str, expected_match: str
):
    patch = (
        "diff --git a/hello.txt b/hello.txt\n"
        f"{mode_line}\n"
        "--- a/hello.txt\n"
        "+++ b/hello.txt\n"
        "@@ -1 +1 @@\n"
        "-before\n"
        "+after\n"
    )
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError, match=expected_match):
            workspace.apply_patch(patch)


def test_rejects_binary_patches_and_mode_only_sections_even_after_valid_hunk(repository: Path):
    binary_patch = (
        "diff --git a/hello.txt b/hello.txt\n"
        "--- a/hello.txt\n"
        "+++ b/hello.txt\n"
        "@@ -1 +1 @@\n"
        "-before\n"
        "+after\n"
        'diff --git "a/.git/hooks/evil" "b/.git/hooks/evil"\n'
        "new file mode 100755\n"
        "GIT binary patch\n"
        "literal 0\n"
        "HcmV?d00001\n"
    )
    binary_differ_patch = (
        "diff --git a/hello.txt b/hello.txt\n"
        "--- a/hello.txt\n"
        "+++ b/hello.txt\n"
        "@@ -1 +1 @@\n"
        "-before\n"
        "+after\n"
        "diff --git a/img.bin b/img.bin\n"
        "Binary files a/img.bin and b/img.bin differ\n"
    )
    mode_only_patch = "diff --git a/hello.txt b/hello.txt\nold mode 100644\nnew mode 100755\n"
    with RepositoryWorkspace(repository) as workspace:
        for bad_patch in (binary_patch, binary_differ_patch, mode_only_patch):
            with pytest.raises(InvalidPatchError):
                workspace.apply_patch(bad_patch)
            assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "before\n"


def test_allows_triple_dash_and_plus_inside_active_hunks_and_no_newline_marker(
    repository: Path,
):
    (repository / "notes.txt").write_text("-- ../escape\n-- .git/config\n", encoding="utf-8")
    _git(repository, "add", "notes.txt")
    _git(repository, "commit", "-qm", "notes")

    patch = (
        "diff --git a/notes.txt b/notes.txt\n"
        "--- a/notes.txt\n"
        "+++ b/notes.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "--- ../escape\n"
        "--- .git/config\n"
        "+++ safe line 1\n"
        "+++ safe line 2\n"
        r"\ No newline at end of file"
        "\n"
    )
    with RepositoryWorkspace(repository) as workspace:
        workspace.apply_patch(patch)
        assert (workspace.path / "notes.txt").read_text(encoding="utf-8") == (
            "++ safe line 1\n++ safe line 2"
        )


@pytest.mark.parametrize(
    "bad_hunk_patch",
    [
        # Truncated hunk: declares 2 old lines, only provides 1.
        "--- a/hello.txt\n+++ b/hello.txt\n@@ -1,2 +1,1 @@\n-before\n",
        # Extra hunk line exceeding declared count.
        "--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1 @@\n-before\n+after\n+extra\n",
        # Hunk header before file headers.
        "diff --git a/hello.txt b/hello.txt\n@@ -1 +1 @@\n-before\n+after\n",
        # Incomplete file header missing +++
        "--- a/hello.txt\n@@ -1 +1 @@\n-before\n+after\n",
    ],
)
def test_rejects_malformed_hunk_counts_and_transitions(repository: Path, bad_hunk_patch: str):
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(bad_hunk_patch)


def test_rejects_windows_drive_relative_patch_path(repository: Path):
    patch = "--- a/C:hello.txt\n+++ b/C:hello.txt\n@@ -1 +1 @@\n-before\n+after\n"
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError):
            workspace.apply_patch(patch)


def test_multifile_patch_is_atomic_on_prevalidation_or_context_failure(repository: Path):
    (repository / "second.txt").write_text("actual\n", encoding="utf-8")
    _git(repository, "add", "second.txt")
    _git(repository, "commit", "-qm", "second")

    # Case 1: Second file fails pre-validation (path traversal).
    prevalidation_fail_patch = (
        "diff --git a/hello.txt b/hello.txt\n"
        "--- a/hello.txt\n"
        "+++ b/hello.txt\n"
        "@@ -1 +1 @@\n"
        "-before\n"
        "+after\n"
        "diff --git a/../escape.txt b/../escape.txt\n"
        "--- a/../escape.txt\n"
        "+++ b/../escape.txt\n"
        "@@ -1 +1 @@\n"
        "-x\n"
        "+y\n"
    )
    # Case 2: Second file passes static validation, fails git apply --check context match.
    context_fail_patch = (
        "diff --git a/hello.txt b/hello.txt\n"
        "--- a/hello.txt\n"
        "+++ b/hello.txt\n"
        "@@ -1 +1 @@\n"
        "-before\n"
        "+after\n"
        "diff --git a/second.txt b/second.txt\n"
        "--- a/second.txt\n"
        "+++ b/second.txt\n"
        "@@ -1 +1 @@\n"
        "-WRONG_CONTEXT\n"
        "+updated\n"
    )
    with RepositoryWorkspace(repository) as workspace:
        for patch in (prevalidation_fail_patch, context_fail_patch):
            with pytest.raises(InvalidPatchError):
                workspace.apply_patch(patch)
            assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "before\n"
            assert (workspace.path / "second.txt").read_text(encoding="utf-8") == "actual\n"


def test_rejects_arbitrary_p1_prefix_bypass_attempts(repository: Path, tmp_path: Path):
    import os

    for bad_prefix_patch in (
        "--- x/.git/config\n+++ x/.git/config\n@@ -1 +1 @@\n-x\n+y\n",
        "--- foo/CON.txt\n+++ foo/CON.txt\n@@ -1 +1 @@\n-x\n+y\n",
    ):
        with RepositoryWorkspace(repository) as workspace:
            with pytest.raises(InvalidPatchError, match="prefix"):
                workspace.apply_patch(bad_prefix_patch)

    if os.name == "nt":
        import _winapi

        outside = tmp_path / "outside_p1"
        outside.mkdir()
        with RepositoryWorkspace(repository) as workspace:
            junction = workspace.path / "ext_dir"
            try:
                _winapi.CreateJunction(str(outside), str(junction))
            except OSError:
                return
            junc_patch = "--- /dev/null\n+++ x/ext_dir/pwned.txt\n@@ -0,0 +1 @@\n+pwned\n"
            with pytest.raises(InvalidPatchError, match="prefix"):
                workspace.apply_patch(junc_patch)
            assert not (outside / "pwned.txt").exists()


def test_apply_agent_result_refuses_redacted_patch_and_applies_unredacted(repository: Path):
    """FS-11: Redacted AgentResult.patch fails explicitly on replay; unredacted succeeds."""
    from repoforge.agents.models import AgentExecutionStatus, AgentResult

    redacted = AgentResult(
        status=AgentExecutionStatus.SUCCEEDED,
        patch="--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1 @@\n-before\n+[REDACTED]\n",
        patch_redacted=True,
    )
    unredacted = AgentResult(
        status=AgentExecutionStatus.SUCCEEDED,
        patch=_patch(),
        patch_redacted=False,
    )
    with RepositoryWorkspace(repository) as workspace:
        with pytest.raises(InvalidPatchError, match="redacted"):
            workspace.apply_agent_result(redacted)
        assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "before\n"

        workspace.apply_agent_result(unredacted)
        assert (workspace.path / "hello.txt").read_text(encoding="utf-8") == "after\n"
