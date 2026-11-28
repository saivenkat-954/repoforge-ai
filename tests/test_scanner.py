
from repoforge.scanner import scan_repository


def test_scanner_detects_python_files(tmp_path):
    (tmp_path / "main.py").write_text(
        "print('hello')",
        encoding="utf-8"
    )

    (tmp_path / "test_main.py").write_text(
        "def test_demo(): pass",
        encoding="utf-8"
    )

    result = scan_repository(str(tmp_path))

    assert result["total_files"] == 2
    assert result["languages"]["Python"] == 2
    assert len(result["test_files"]) == 1


def test_scanner_detects_config_files(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "pytest",
        encoding="utf-8"
    )

    result = scan_repository(str(tmp_path))

    assert "requirements.txt" in result["config_files"]


def test_scanner_ignores_virtual_environment(tmp_path):
    ignored = tmp_path / ".venv"
    ignored.mkdir()

    (ignored / "hidden.py").write_text(
        "print('hidden')",
        encoding="utf-8"
    )

    (tmp_path / "main.py").write_text(
        "print('visible')",
        encoding="utf-8"
    )

    result = scan_repository(str(tmp_path))

    assert result["total_files"] == 1


def test_scanner_rejects_invalid_directory():
    import pytest

    with pytest.raises(ValueError):
        scan_repository("nonexistent-repoforge-folder")
