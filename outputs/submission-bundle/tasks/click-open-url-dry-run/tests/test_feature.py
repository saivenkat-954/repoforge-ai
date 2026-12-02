import subprocess
import pytest
from click._termui_impl import open_url


def test_open_url_dry_run_skips_subprocess_and_returns_zero(monkeypatch):
    def fail_popen(*args, **kwargs):
        raise AssertionError("subprocess.Popen must not be called during dry_run")

    monkeypatch.setattr(subprocess, "Popen", fail_popen)
    assert open_url("https://example.com", dry_run=True) == 0


def test_open_url_dry_run_rejects_empty_url():
    with pytest.raises(ValueError, match="URL must not be empty"):
        open_url("   ", dry_run=True)
