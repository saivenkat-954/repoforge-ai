import json
from enum import StrEnum
from pathlib import Path

import pytest

from repoforge.exporter import (
    export_json,
    export_markdown,
    export_report,
)


class SampleDifficulty(StrEnum):
    EASY = "easy"


def sample_report():
    return {
        "project": "RepoForge AI",
        "repository": "sample-repository",
        "pipeline_status": "completed",
        "context_summary": {
            "languages": ["Python"],
            "frameworks": ["FastAPI"],
            "candidate_files": 3,
            "test_files": 2,
        },
        "generation": {
            "requested_count": 1,
            "generated_count": 1,
            "verified_count": 1,
            "rejected_count": 0,
            "average_quality_score": 95.0,
            "quality_grade": "excellent",
            "validation_status": "completed",
            "validation": {"passed": True},
            "tasks": [
                {
                    "task_id": "TASK-001",
                    "title": "Improve repository validation",
                    "description": "Improve validation for repository input paths.",
                    "difficulty": "easy",
                    "category": "bug_fix",
                    "quality_score": 95,
                    "quality_grade": "excellent",
                    "relevant_files": ["src/validator.py"],
                    "requirements": ["Reject invalid repository paths."],
                    "acceptance_criteria": [{"description": "Invalid paths must be rejected."}],
                    "test_scenarios": ["Test with an invalid repository path."],
                    "quality_recommendations": [],
                }
            ],
        },
    }


def test_export_json_creates_valid_json(tmp_path):
    report = sample_report()
    report["sample_enum"] = SampleDifficulty.EASY
    report["sample_path"] = Path("src/validator.py")

    output_file = export_json(report, tmp_path)

    assert output_file.exists()

    exported = json.loads(output_file.read_text(encoding="utf-8"))

    assert exported["project"] == "RepoForge AI"
    assert exported["sample_enum"] == "easy"
    assert exported["sample_path"] == "src/validator.py"


def test_export_markdown_contains_report_details(tmp_path):
    report = sample_report()

    output_file = export_markdown(report, tmp_path)

    assert output_file.exists()

    content = output_file.read_text(encoding="utf-8")

    assert "# RepoForge AI — Coding Task Report" in content
    assert "Improve repository validation" in content
    assert "src/validator.py" in content
    assert "Reject invalid repository paths." in content
    assert "Validation passed: True" in content


def test_export_report_creates_both_files(tmp_path):
    report = sample_report()

    files = export_report(report, tmp_path)

    json_file = Path(files["json"])
    markdown_file = Path(files["markdown"])

    assert json_file.exists()
    assert markdown_file.exists()
    assert json_file.name == "tasks.json"
    assert markdown_file.name == "report.md"


def test_export_markdown_includes_rejected_tasks_and_unsupported_warnings(tmp_path):
    report = sample_report()
    report["pipeline_status"] = "completed_with_warnings"
    report["context_summary"]["unsupported_analysis"] = [
        {"path": "broken.js", "language": "JavaScript", "reason": "Unbalanced braces detected."}
    ]
    report["generation"]["rejected_count"] = 1
    report["generation"]["verification_success_rate"] = 50.0
    report["generation"]["rejected_tasks"] = [
        {
            "task_id": "RF-BAD001",
            "title": "Duplicate refactor task",
            "errors": ["Task is a duplicate or near-duplicate of an earlier accepted task"],
            "duplicate_of": {"task_id": "RF-BAD001", "similar_to": "TASK-001", "similarity": 0.91},
        }
    ]
    report["generation"]["validation"] = {
        "passed": 1,
        "duplicate_pairs": [{"task_id": "RF-BAD001", "similar_to": "TASK-001", "similarity": 0.91}],
    }

    output_file = export_markdown(report, tmp_path)
    content = output_file.read_text(encoding="utf-8")

    assert "## Rejected Tasks" in content
    assert "RF-BAD001" in content
    assert "Duplicate of: `TASK-001` (similarity: 0.91)" in content
    assert "## Analysis Limitations & Warnings" in content
    assert "broken.js" in content
    assert "Verification success rate: 50.0%" in content


def test_export_markdown_sanitizes_untrusted_fields(tmp_path):
    report = sample_report()
    report["repository"] = "evil-repo\n# Injected Repo Heading\n<script>alert('repo')</script>`"
    report["context_summary"]["unsupported_analysis"] = [
        {
            "path": "src/`bad`\nfile.py",
            "language": "Python\n# Injected Lang\n<script>alert('lang')</script>",
            "reason": "Syntax error\r\n# Injected Reason\n<script>alert('reason')</script>",
        }
    ]
    report["generation"]["tasks"] = [
        {
            "task_id": "TASK-ADV-1",
            "title": "Fix `parser`\n# Injected Title\n<script>alert('title')</script>",
            "description": (
                "Line one <script>alert('desc')</script>\r\n"
                "# Injected Desc Heading\n"
                "  ## Nested Heading\n"
                "Inline `code` remains."
            ),
            "difficulty": "medium",
            "category": "security",
            "quality_score": 90,
            "quality_grade": "excellent",
            "relevant_files": ["src/`injected`\nfile.py"],
            "requirements": [
                "Validate input\n# Injected Req\n<script>alert('req')</script>",
            ],
            "acceptance_criteria": [
                {"description": ("Reject payload\n# Injected Crit\n<script>alert('crit')</script>")}
            ],
            "test_scenarios": [
                "Run test\n# Injected Test\n<script>alert('test')</script>",
            ],
            "quality_recommendations": [],
        }
    ]

    output_file = export_markdown(report, tmp_path)
    content = output_file.read_text(encoding="utf-8")

    assert "<script>" not in content
    assert "</script>" not in content
    assert "&lt;script&gt;" in content
    assert "&lt;/script&gt;" in content

    for injected_heading in (
        "\n# Injected Repo Heading",
        "\n# Injected Lang",
        "\n# Injected Reason",
        "\n# Injected Title",
        "\n# Injected Desc Heading",
        "\n  ## Nested Heading",
        "\n# Injected Req",
        "\n# Injected Crit",
        "\n# Injected Test",
    ):
        assert injected_heading not in content

    assert "\\# Injected Desc Heading" in content
    assert "  \\## Nested Heading" in content
    assert "`src/'injected' file.py`" in content
    assert "`src/'bad' file.py`" in content


def test_export_rejects_real_symlinks_for_output_dir_and_file(tmp_path):
    report = sample_report()
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    dir_link = tmp_path / "dir_link"

    try:
        dir_link.symlink_to(real_dir, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlink creation requires elevated privileges on this Windows host")
        raise

    with pytest.raises(ValueError, match="symlinked output directory"):
        export_json(report, dir_link)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_markdown(report, dir_link)

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    target_json = tmp_path / "target.json"
    target_json.write_text("keep-json", encoding="utf-8")
    target_md = tmp_path / "target.md"
    target_md.write_text("keep-md", encoding="utf-8")

    (out_dir / "tasks.json").symlink_to(target_json)
    (out_dir / "report.md").symlink_to(target_md)

    with pytest.raises(ValueError, match="symlinked output file"):
        export_json(report, out_dir)
    with pytest.raises(ValueError, match="symlinked output file"):
        export_markdown(report, out_dir)

    assert target_json.read_text(encoding="utf-8") == "keep-json"
    assert target_md.read_text(encoding="utf-8") == "keep-md"


def test_export_rejects_symlinks_deterministic_monkeypatch(tmp_path, monkeypatch):
    report = sample_report()

    out_dir = tmp_path / "symlink_dir"
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == out_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_json(report, out_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_markdown(report, out_dir)

    file_dir = tmp_path / "normal_dir"
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: self in {file_dir / "tasks.json", file_dir / "report.md"},
    )
    with pytest.raises(ValueError, match="symlinked output file"):
        export_json(report, file_dir)
    with pytest.raises(ValueError, match="symlinked output file"):
        export_markdown(report, file_dir)


def test_export_rejects_symlinked_parent_ancestor(tmp_path, monkeypatch):
    report = sample_report()
    parent_link = tmp_path / "parent_link"
    nested_dir = parent_link / "nested"

    monkeypatch.setattr(Path, "is_symlink", lambda self: self == parent_link)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_json(report, nested_dir)
    with pytest.raises(ValueError, match="symlinked output directory"):
        export_markdown(report, nested_dir)


def test_reject_symlink_ancestors_checks_shallow_relative_paths_on_posix(tmp_path, monkeypatch):
    """M-NEW-2: Shallow relative paths like sym_dir/sub must not skip ancestor checks on POSIX."""
    from repoforge import exporter

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(exporter, "_is_posix", lambda: True)

    for rel_target in (Path("sym_dir/sub"), Path("output/evaluation")):
        symlinked_parent = rel_target.parent
        monkeypatch.setattr(Path, "is_symlink", lambda self, p=symlinked_parent: self == p)
        with pytest.raises(ValueError, match="symlinked output directory"):
            exporter._prepare_output_file(rel_target, "tasks.json")
        assert not rel_target.exists()


def test_reject_symlink_ancestors_allows_absolute_posix_root_mount_only(monkeypatch):
    """
    M-NEW-2: Absolute POSIX depth<=2 mount check keeps working without exempting
    relative paths.
    """
    from repoforge import exporter

    monkeypatch.setattr(exporter, "_is_posix", lambda: True)

    class _FakeAncestor:
        def __init__(self, parts, absolute, symlink=False):
            self.parts = parts
            self._absolute = absolute
            self._symlink = symlink
            self.parent = self if len(parts) <= 1 else None

        def is_absolute(self):
            return self._absolute

        def is_symlink(self):
            return self._symlink

        def lstat(self):
            import stat
            from types import SimpleNamespace

            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0)

    class _FakePath:
        def __init__(self, parents):
            self.parents = parents

    # Absolute 2-part mount (e.g. /tmp -> /private/tmp on macOS) is exempted.
    abs_mount = _FakeAncestor(("/", "tmp"), absolute=True, symlink=True)
    abs_root = _FakeAncestor(("/",), absolute=True, symlink=False)
    exporter._reject_symlink_ancestors(_FakePath([abs_mount, abs_root]))

    # Relative 2-part path is never exempted.
    rel_dir = _FakeAncestor(("a", "sym_dir"), absolute=False, symlink=True)
    rel_top = _FakeAncestor(("a",), absolute=False, symlink=False)
    with pytest.raises(ValueError, match="symlinked output directory"):
        exporter._reject_symlink_ancestors(_FakePath([rel_dir, rel_top]))


def test_export_report_prevalidates_both_files_before_writing(tmp_path, monkeypatch):
    """M-NEW-1: Symlinked report.md must fail before tasks.json is written."""
    from repoforge.exporter import export_report

    out_dir = tmp_path / "out_pair"
    out_dir.mkdir()
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == out_dir / "report.md")

    with pytest.raises(ValueError, match="symlinked output file"):
        export_report(sample_report(), out_dir)
    assert not (out_dir / "tasks.json").exists()


def test_exporter_rejects_ntfs_junction_and_mid_write_target_swap(tmp_path, monkeypatch):
    """FS-10: Reject NTFS junctions and target link swaps between validation and write."""
    import os

    from repoforge import exporter

    if os.name == "nt":
        import _winapi

        outside = tmp_path / "outside_export"
        outside.mkdir()
        junction_dir = tmp_path / "junc_out"
        try:
            _winapi.CreateJunction(str(outside), str(junction_dir))
        except OSError:
            pass
        else:
            try:
                with pytest.raises(ValueError, match="symlinked output directory"):
                    exporter.export_json(sample_report(), junction_dir)
                assert not (outside / "tasks.json").exists()
            finally:
                if junction_dir.exists():
                    os.rmdir(junction_dir)

    # Simulate target becoming a symlink/junction right before os.replace in _safe_write_text.
    race_dir = tmp_path / "race_out"
    race_dir.mkdir()
    target_file = race_dir / "tasks.json"
    real_replace = exporter.os.replace

    calls = 0
    real_check = exporter.is_symlink_or_junction

    def fake_check(path: Path) -> bool:
        if path == target_file and calls > 0:
            return True
        return real_check(path)

    def spy_replace(src, dst):
        nonlocal calls
        calls += 1
        return real_replace(src, dst)

    # Trigger fake_check returning True on the pre-replace check inside _safe_write_text.
    monkeypatch.setattr(exporter.os, "replace", spy_replace)
    orig_fdopen = exporter.os.fdopen

    def swap_after_write(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_fdopen(*args, **kwargs)

    monkeypatch.setattr(exporter.os, "fdopen", swap_after_write)
    monkeypatch.setattr(exporter, "is_symlink_or_junction", fake_check)

    with pytest.raises(ValueError, match="symlinked output file"):
        exporter.export_json(sample_report(), race_dir)
    assert not target_file.exists()
