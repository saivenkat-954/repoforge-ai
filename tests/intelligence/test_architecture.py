from pathlib import Path

import pytest

from repoforge.intelligence import architecture
from repoforge.intelligence.architecture import analyze_architecture
from repoforge.intelligence.file_discovery import IGNORED_DIRS


def test_analyze_architecture_rejects_invalid_paths(tmp_path):
    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_architecture(str(tmp_path / "missing"))

    file_path = tmp_path / "file.txt"
    file_path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid repository directory"):
        analyze_architecture(str(file_path))


def test_analyze_architecture_reports_sorted_dirs_and_counts_excluding_ignored(tmp_path):
    for ignored in (".git", "node_modules", ".pytest_cache", "dist", "build"):
        assert ignored in IGNORED_DIRS
        ignored_dir = tmp_path / ignored
        ignored_dir.mkdir()
        (ignored_dir / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    (tmp_path / "zebra").mkdir()
    (tmp_path / "zebra" / "z.py").write_text("z = 1\n", encoding="utf-8")

    (tmp_path / "alpha").mkdir()
    (tmp_path / "alpha" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (tmp_path / "alpha" / "nested").mkdir()
    (tmp_path / "alpha" / "nested" / "b.py").write_text("b = 2\n", encoding="utf-8")
    (tmp_path / "alpha" / "node_modules").mkdir()
    (tmp_path / "alpha" / "node_modules" / "skip.js").write_text("", encoding="utf-8")

    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text("# readme\n", encoding="utf-8")

    result = analyze_architecture(str(tmp_path))

    assert result["root_directories"] == ["alpha", "docs", "src", "tests", "zebra"]
    assert result["directory_file_counts"] == {
        "alpha": 2,
        "docs": 0,
        "src": 0,
        "tests": 0,
        "zebra": 1,
    }
    assert result["has_src"] is True
    assert result["has_tests"] is True
    assert result["has_docs"] is True


def test_analyze_architecture_has_flags_false_when_regular_files(tmp_path):
    (tmp_path / "src").write_text("not a dir", encoding="utf-8")
    (tmp_path / "tests").write_text("not a dir", encoding="utf-8")
    (tmp_path / "docs").write_text("not a dir", encoding="utf-8")

    result = analyze_architecture(str(tmp_path))

    assert result["has_src"] is False
    assert result["has_tests"] is False
    assert result["has_docs"] is False
    assert result["root_directories"] == []


def test_analyze_architecture_has_flags_false_when_symlinks(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "real_dir").mkdir()
    (tmp_path / "real_dir" / "item.py").write_text("x = 1\n", encoding="utf-8")

    original_is_within_root = architecture.is_within_root

    def fake_is_within_root(path: Path, resolved_root: Path) -> bool:
        if path.name in {"src", "tests", "docs"}:
            return False
        return original_is_within_root(path, resolved_root)

    monkeypatch.setattr(architecture, "is_within_root", fake_is_within_root)

    result = analyze_architecture(str(tmp_path))

    assert result["has_src"] is False
    assert result["has_tests"] is False
    assert result["has_docs"] is False
    assert result["root_directories"] == ["real_dir"]
    assert result["directory_file_counts"] == {"real_dir": 1}
