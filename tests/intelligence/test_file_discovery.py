"""Focused tests for shared filesystem and ignored-directory primitives."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from repoforge.intelligence import file_discovery
from repoforge.intelligence.file_discovery import (
    IGNORED_DIRS,
    is_ignored_dir,
    is_symlink_or_junction,
    is_within_root,
)


def test_ordinary_file_and_directory_return_false(tmp_path: Path) -> None:
    regular_dir = tmp_path / "pkg"
    regular_dir.mkdir()
    regular_file = regular_dir / "module.py"
    regular_file.write_text("x = 1\n", encoding="utf-8")

    assert is_symlink_or_junction(regular_dir) is False
    assert is_symlink_or_junction(regular_file) is False
    assert is_within_root(regular_dir, tmp_path.resolve()) is True
    assert is_within_root(regular_file, tmp_path.resolve()) is True


def test_missing_paths_return_false_safely(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.py"
    regular_file = tmp_path / "file.txt"
    regular_file.write_text("hi\n", encoding="utf-8")
    not_a_dir_child = regular_file / "child.txt"

    assert is_symlink_or_junction(missing) is False
    assert is_symlink_or_junction(not_a_dir_child) is False
    assert is_within_root(missing, tmp_path.resolve()) is True
    assert is_within_root(tmp_path / ".." / "outside.py", tmp_path.resolve()) is False


def test_permission_and_os_errors_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "restricted.py"
    target.write_text("x = 1\n", encoding="utf-8")

    def raise_permission_error(_self: Path) -> os.stat_result:
        raise PermissionError("Access is denied")

    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    if hasattr(Path, "is_junction"):
        monkeypatch.setattr(Path, "is_junction", lambda _self: False)
    monkeypatch.setattr(Path, "lstat", raise_permission_error)

    with pytest.raises(PermissionError):
        is_symlink_or_junction(target)
    assert is_within_root(target, tmp_path.resolve()) is False


def test_real_symlink_returns_true_where_supported(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.py"
    outside_file.write_text("SECRET = 1\n", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    link_path = repo / "linked.py"

    try:
        link_path.symlink_to(outside_file)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlink creation requires elevated privileges on Windows (winerror 1314)")
        raise

    assert is_symlink_or_junction(link_path) is True
    assert is_within_root(link_path, repo.resolve()) is False


def test_posix_symlink_lstat_branch_detected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate = tmp_path / "posix_link"
    candidate.write_text("placeholder\n", encoding="utf-8")

    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    if hasattr(Path, "is_junction"):
        monkeypatch.setattr(Path, "is_junction", lambda _self: False)
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda _self: SimpleNamespace(st_mode=stat.S_IFLNK | 0o777),
    )

    assert is_symlink_or_junction(candidate) is True
    assert is_within_root(candidate, tmp_path.resolve()) is False


def test_real_windows_ntfs_junction_detected_and_blocked(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("NTFS junctions are Windows-specific")

    import _winapi

    outside = tmp_path / "outside_target"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret\n", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    junction = repo / "junction_dir"

    try:
        _winapi.CreateJunction(str(outside), str(junction))
    except OSError as exc:
        pytest.skip(f"NTFS junction creation unavailable in environment: {exc}")

    try:
        assert junction.is_symlink() is False
        assert is_symlink_or_junction(junction) is True
        assert is_within_root(junction, repo.resolve()) is False
    finally:
        if junction.exists():
            os.rmdir(junction)


def test_windows_junction_detected_without_path_is_junction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure Python 3.11 environments lacking Path.is_junction() still detect junctions."""
    candidate = tmp_path / "legacy_py311_junction"
    candidate.mkdir()

    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    if hasattr(Path, "is_junction"):
        monkeypatch.delattr(Path, "is_junction")

    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda _self: SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755,
            st_file_attributes=reparse_attr | 0x10,
            st_reparse_tag=mount_tag,
        ),
    )

    assert is_symlink_or_junction(candidate) is True
    assert is_within_root(candidate, tmp_path.resolve()) is False


def test_windows_non_link_reparse_points_not_misclassified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloud/WOF reparse tags (e.g. OneDrive) must not be misclassified as links."""
    candidate = tmp_path / "cloud_synced_dir"
    candidate.mkdir()

    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    if hasattr(Path, "is_junction"):
        monkeypatch.setattr(Path, "is_junction", lambda _self: False)

    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    onedrive_cloud_tag = 0x9000001A
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda _self: SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755,
            st_file_attributes=reparse_attr | 0x10,
            st_reparse_tag=onedrive_cloud_tag,
        ),
    )

    assert is_symlink_or_junction(candidate) is False
    assert is_within_root(candidate, tmp_path.resolve()) is True


def test_is_ignored_dir_normalization_preserves_set() -> None:
    assert ".git" in IGNORED_DIRS
    assert is_ignored_dir(".git", case_insensitive=False) is True
    assert is_ignored_dir(".GIT", case_insensitive=False) is False
    assert is_ignored_dir(".GIT", case_insensitive=True) is True
    assert is_ignored_dir(".Venv", case_insensitive=True) is True
    assert is_ignored_dir("Node_Modules", case_insensitive=True) is True

    # Unrelated directory names must never be ignored.
    for unrelated in ("src", "git", "my_venv", "build_tools", "targets", "dist_extra"):
        assert is_ignored_dir(unrelated, case_insensitive=True) is False
        assert is_ignored_dir(unrelated, case_insensitive=False) is False


def test_is_ignored_dir_auto_detects_platform_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: True)
    assert is_ignored_dir(".GIT") is True
    assert is_ignored_dir(".Venv") is True
    assert is_ignored_dir("src") is False

    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: False)
    assert is_ignored_dir(".GIT") is False
    assert is_ignored_dir(".git") is True


def test_iter_repository_files_prunes_case_variant_ignored_dirs_and_junctions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_discovery, "_is_windows_platform", lambda: True)

    repo = tmp_path / "repo"
    (repo / ".GIT").mkdir(parents=True)
    (repo / ".GIT" / "config").write_text("[core]\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    discovered = [
        p.relative_to(repo).as_posix() for p in file_discovery.iter_repository_files(repo)
    ]
    assert discovered == ["src/app.py"]

    if os.name == "nt":
        import _winapi

        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.py").write_text("SECRET = 1\n", encoding="utf-8")
        junction = repo / "ext_junc"
        try:
            _winapi.CreateJunction(str(outside), str(junction))
        except OSError:
            return
        try:
            after_junc = [
                p.relative_to(repo).as_posix() for p in file_discovery.iter_repository_files(repo)
            ]
            assert after_junc == ["src/app.py"]
        finally:
            if junction.exists():
                os.rmdir(junction)
