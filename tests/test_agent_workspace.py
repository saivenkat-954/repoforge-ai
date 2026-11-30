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


def test_rejects_quoted_patch_paths(repository: Path):
    patch = '--- "a/hello.txt"\n+++ "b/hello.txt"\n@@ -1 +1 @@\n-before\n+after\n'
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
