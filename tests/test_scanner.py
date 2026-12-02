from pathlib import Path

import pytest

from repoforge.intelligence import file_discovery
from repoforge.scanner import IGNORED_DIRS, scan_repository


def test_scanner_detects_python_files(tmp_path):
    (tmp_path / "main.py").write_text("print('hello')", encoding="utf-8")

    (tmp_path / "test_main.py").write_text("def test_demo(): pass", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert result["total_files"] == 2
    assert result["languages"]["Python"] == 2
    assert len(result["test_files"]) == 1


def test_scanner_detects_config_files(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert "requirements.txt" in result["config_files"]


def test_scanner_ignores_virtual_environment(tmp_path):
    ignored = tmp_path / ".venv"
    ignored.mkdir()

    (ignored / "hidden.py").write_text("print('hidden')", encoding="utf-8")

    (tmp_path / "main.py").write_text("print('visible')", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert result["total_files"] == 1


def test_scanner_rejects_invalid_directory(tmp_path):
    with pytest.raises(ValueError):
        scan_repository("nonexistent-repoforge-folder")

    regular_file = tmp_path / "file.txt"
    regular_file.write_text("not a dir", encoding="utf-8")
    with pytest.raises(ValueError):
        scan_repository(str(regular_file))


def test_scanner_test_file_classification_avoids_false_positives(tmp_path):
    (tmp_path / "latest.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "inspector.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "spec_helper_config.json").write_text("{}", encoding="utf-8")

    (tmp_path / "test_orders.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (tmp_path / "orders_test.go").write_text("package orders\n", encoding="utf-8")
    (tmp_path / "app.spec.ts").write_text("describe('app', () => {})\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "helper.py").write_text("def make(): pass\n", encoding="utf-8")
    (tmp_path / "tests" / "__init__.py").write_text("", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert result["test_files"] == [
        "app.spec.ts",
        "orders_test.go",
        "test_orders.py",
        "tests/helper.py",
    ]
    assert "latest.py" not in result["test_files"]
    assert "inspector.py" not in result["test_files"]
    assert "spec_helper_config.json" not in result["test_files"]
    assert "tests/__init__.py" not in result["test_files"]


def test_scanner_prunes_ignored_directories(tmp_path):
    required_ignored = {
        ".git",
        "node_modules",
        ".pytest_cache",
        "target",
        "vendor",
        ".next",
        "dist",
        "build",
    }
    assert required_ignored.issubset(IGNORED_DIRS)

    for dirname in required_ignored:
        d = tmp_path / dirname
        d.mkdir()
        (d / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def run(): pass\n", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert result["files"] == ["src/app.py"]
    assert result["total_files"] == 1
    assert result["source_directories"] == ["src"]


def test_scanner_detects_multilanguage_extensions_and_configs(tmp_path):
    (tmp_path / "app.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "index.js").write_text("console.log(1)\n", encoding="utf-8")
    (tmp_path / "ui.tsx").write_text("export const x = 1;\n", encoding="utf-8")
    (tmp_path / "main.go").write_text("package main\n", encoding="utf-8")
    (tmp_path / "Main.java").write_text("class Main {}\n", encoding="utf-8")
    (tmp_path / "lib.c").write_text("int f() { return 0; }\n", encoding="utf-8")
    (tmp_path / "engine.cpp").write_text("int g() { return 0; }\n", encoding="utf-8")

    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "package.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "go.mod").write_text("module example.com/m\n", encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text("{}\n", encoding="utf-8")

    result = scan_repository(str(tmp_path))

    assert result["languages"] == {
        "C": 1,
        "C++": 1,
        "Go": 1,
        "Java": 1,
        "JavaScript": 1,
        "Python": 1,
        "TypeScript": 1,
    }
    assert result["config_files"] == [
        "go.mod",
        "package.json",
        "pyproject.toml",
        "tsconfig.json",
    ]


def test_scanner_rejects_real_symlinks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.py"
    outside_file.write_text("SECRET = '123'\n", encoding="utf-8")

    outside_dir = outside / "pkg"
    outside_dir.mkdir()
    (outside_dir / "leak.py").write_text("LEAK = True\n", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "safe.py").write_text("OK = True\n", encoding="utf-8")

    try:
        (repo / "linked_file.py").symlink_to(outside_file)
        (repo / "linked_dir").symlink_to(outside_dir, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlink creation requires elevated privileges on Windows (winerror 1314)")
        raise

    result = scan_repository(str(repo))

    assert result["files"] == ["safe.py"]
    assert result["total_files"] == 1


def test_scanner_rejects_symlinks_and_outside_boundaries_deterministically(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "safe.py").write_text("OK = True\n", encoding="utf-8")
    (repo / "linked.py").write_text("SYMLINKED = True\n", encoding="utf-8")
    (repo / "linked_dir").mkdir()
    (repo / "linked_dir" / "inside.py").write_text("HIDDEN = True\n", encoding="utf-8")
    (repo / "escaped_dir").mkdir()
    (repo / "escaped_dir" / "escape.py").write_text("ESCAPE = True\n", encoding="utf-8")

    original_is_symlink = Path.is_symlink
    original_is_within_root = file_discovery.is_within_root

    def fake_is_symlink(self: Path) -> bool:
        if self.name in {"linked.py", "linked_dir"}:
            return True
        return original_is_symlink(self)

    def fake_is_within_root(path: Path, resolved_root: Path) -> bool:
        if path.name == "escaped_dir":
            return False
        return original_is_within_root(path, resolved_root)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    monkeypatch.setattr(file_discovery, "is_within_root", fake_is_within_root)

    result = scan_repository(str(repo))

    assert result["files"] == ["safe.py"]
    assert result["total_files"] == 1
