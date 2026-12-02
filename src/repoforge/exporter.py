import json
import os
import re
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any

from repoforge.intelligence.file_discovery import is_symlink_or_junction

_HTML_TAG_RE = re.compile(r"<(/?[a-zA-Z!][^>]*)>")
_HEADING_PREFIX_RE = re.compile(r"^(\s{0,3})(#+)")

_MAX_TEMP_PATH_LOOKBACK = 1024
_ROOT_DELIMITERS = frozenset(" \t\"'`([=,:;<")
_FORBIDDEN_TAIL_CHARS = frozenset('"`<>|;*?\r\n\t:')
_TEMP_MARKER_RE = re.compile(
    r"[/\\](repoforge(?:_agent_|_task_|-codex-|_sandbox_)[A-Za-z0-9_-]+"
    r"(?:[/\\]+workspace(?![A-Za-z0-9_-]))?[/\\]*)"
)
_ROOT_CANDIDATE_RE = re.compile(
    r"(?:"
    r"file:///(?:[A-Za-z]:[/\\]+)?"
    r"|(?:\\\\|//)[A-Za-z0-9_.-]+[/\\]+"
    r"|/?[A-Za-z]:[/\\]+"
    r"|/(?!/)"
    r")"
)


def _is_posix() -> bool:
    return os.name != "nt"


def _reject_symlink_ancestors(path: Path) -> None:
    """Reject symlinked or junction ancestor directories while ignoring OS-level root mounts."""

    for ancestor in path.parents:
        if ancestor == ancestor.parent:
            continue
        if _is_posix() and ancestor.is_absolute() and len(ancestor.parts) <= 2:
            continue
        if is_symlink_or_junction(ancestor):
            raise ValueError(f"Refusing to write to symlinked output directory: {ancestor}")


def _prepare_output_file(output_directory: str | Path, filename: str) -> Path:
    """Validate output directory and file paths, rejecting symlinks/junctions before writing."""

    output_dir = Path(output_directory)
    if is_symlink_or_junction(output_dir):
        raise ValueError(f"Refusing to write to symlinked output directory: {output_dir}")
    _reject_symlink_ancestors(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / filename
    if is_symlink_or_junction(output_file):
        raise ValueError(f"Refusing to overwrite symlinked output file: {output_file}")

    return output_file


def _prepare_target_file(
    output_path: str | Path,
    default_filename: str,
    expected_suffix: str,
) -> Path:
    """Validate a file-or-directory export target and reject symlinked/junction paths."""

    target = Path(output_path)
    if target.suffix.lower() == expected_suffix.lower():
        if is_symlink_or_junction(target):
            raise ValueError(f"Refusing to overwrite symlinked output file: {target}")
        parent = target.parent
        if is_symlink_or_junction(parent):
            raise ValueError(f"Refusing to write to symlinked output directory: {parent}")
        _reject_symlink_ancestors(parent)
        parent.mkdir(parents=True, exist_ok=True)
        if is_symlink_or_junction(target):
            raise ValueError(f"Refusing to overwrite symlinked output file: {target}")
        return target
    return _prepare_output_file(target, default_filename)


def _safe_write_text(target: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Write text via a freshly created O_EXCL/O_NOFOLLOW temp file and os.replace.

    Re-validates target and ancestor link status immediately before opening to
    narrow TOCTOU windows. Note: without OS-level directory-fd openat semantics
    across all platforms, concurrent privileged parent-directory swaps cannot be
    eliminated at the kernel level.
    """
    if is_symlink_or_junction(target):
        raise ValueError(f"Refusing to overwrite symlinked output file: {target}")
    if is_symlink_or_junction(target.parent):
        raise ValueError(f"Refusing to write to symlinked output directory: {target.parent}")
    _reject_symlink_ancestors(target)

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(fd)
    os.unlink(tmp_name)
    tmp_path = Path(tmp_name)
    try:
        file_fd = os.open(tmp_path, flags, 0o600)
        try:
            with os.fdopen(file_fd, "w", encoding=encoding) as handle:
                handle.write(content)
        except Exception:
            try:
                os.close(file_fd)
            except OSError:
                pass
            raise
        if is_symlink_or_junction(target) or is_symlink_or_junction(target.parent):
            raise ValueError(f"Refusing to overwrite symlinked output file: {target}")
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _find_temp_root_start(text: str, line_floor: int, marker_token_start: int) -> int | None:
    """Walk backward within a bounded window to find a genuine absolute path root."""

    scan_floor = max(line_floor, marker_token_start - _MAX_TEMP_PATH_LOOKBACK)
    window = text[scan_floor:marker_token_start]
    candidates = list(_ROOT_CANDIDATE_RE.finditer(window))
    for match in reversed(candidates):
        rel_start, rel_end = match.span()
        matched = match.group()
        abs_start = scan_floor + rel_start
        if abs_start > line_floor:
            prev = text[abs_start - 1]
            if prev not in _ROOT_DELIMITERS:
                continue
            if (matched.startswith("\\\\") or matched.startswith("//")) and prev == ":":
                continue
            if matched == "/" and prev == ":":
                before = text[max(line_floor, abs_start - 8) : abs_start].lower()
                if before.endswith(("http:", "https:", "ftp:")):
                    continue
        tail = window[rel_end:]
        if any(ch in _FORBIDDEN_TAIL_CHARS for ch in tail):
            continue
        if abs_start > line_floor and text[abs_start - 1] == "'" and "'" in tail:
            if re.search(r"'(?:\s|$|[,:;)\]])", tail):
                continue
        return abs_start
    return None


def _strip_temp_workspace_paths(text: str) -> str:
    """Strip temporary RepoForge workspace prefixes from diagnostics in linear time."""

    if not text or "repoforge" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    line_floor = 0
    for match in _TEMP_MARKER_RE.finditer(text):
        marker_token_start = match.start(1)
        marker_end = match.end()
        last_nl = max(
            text.rfind("\n", line_floor, marker_token_start),
            text.rfind("\r", line_floor, marker_token_start),
        )
        if last_nl >= 0:
            line_floor = last_nl + 1
        root_start = _find_temp_root_start(text, line_floor, marker_token_start)
        if root_start is None:
            continue
        parts.append(text[cursor:root_start])
        cursor = marker_end
        line_floor = marker_end
    if not parts:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def _escape_inline_code(value: Any) -> str:
    """Neutralize newlines and backticks inside inline Markdown code spans."""

    text = re.sub(r"[\r\n\t]+", " ", str(value)).strip()
    return text.replace("`", "'")


def _sanitize_markdown_inline(value: Any) -> str:
    """Sanitize single-line untrusted text for safe Markdown rendering."""

    text = re.sub(r"[\r\n]+", " ", str(value)).strip()
    return _HTML_TAG_RE.sub(r"&lt;\1&gt;", text)


def _sanitize_markdown_block(value: Any) -> str:
    """Neutralize Markdown heading and raw HTML injection in multi-line text."""

    normalized = str(value).replace("\r\n", "\n").replace("\r", "\n")
    escaped_html = _HTML_TAG_RE.sub(r"&lt;\1&gt;", normalized)
    safe_lines = [_HEADING_PREFIX_RE.sub(r"\1\\\2", line) for line in escaped_html.split("\n")]
    return "\n".join(safe_lines)


def _make_json_serializable(value: Any) -> Any:
    """Convert common Python objects into JSON-compatible values."""

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, Path):
        return value.as_posix()

    if hasattr(value, "model_dump"):
        return _make_json_serializable(value.model_dump(mode="json"))

    if isinstance(value, dict):
        return {str(key): _make_json_serializable(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [_make_json_serializable(item) for item in value]

    return value


def export_json(
    report: dict[str, Any],
    output_directory: str | Path,
) -> Path:
    """Export the complete pipeline report as JSON."""

    output_file = _prepare_output_file(output_directory, "tasks.json")

    serializable_report = _make_json_serializable(report)

    _safe_write_text(
        output_file,
        json.dumps(serializable_report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return output_file


def export_markdown(
    report: dict[str, Any],
    output_directory: str | Path,
) -> Path:
    """Export a human-readable task generation report."""

    output_file = _prepare_output_file(output_directory, "report.md")

    generation = report.get("generation", {})
    tasks = generation.get("tasks", [])
    context = report.get("context_summary", {})

    all_gen_avg = generation.get(
        "all_generated_average_quality_score",
        generation.get("average_quality_score", 0),
    )
    grade_dist = (
        ", ".join(
            f"{_sanitize_markdown_inline(k)}: {v}"
            for k, v in generation.get("grade_distribution", {}).items()
        )
        or "None"
    )
    cat_dist = (
        ", ".join(
            f"{_sanitize_markdown_inline(k)}: {v}"
            for k, v in generation.get("category_distribution", {}).items()
        )
        or "None"
    )
    languages = (
        ", ".join(_sanitize_markdown_inline(lang) for lang in context.get("languages", []))
        or "None detected"
    )
    frameworks = (
        ", ".join(_sanitize_markdown_inline(fw) for fw in context.get("frameworks", []))
        or "None detected"
    )

    pipeline_status = _sanitize_markdown_inline(report.get("pipeline_status", "Unknown"))
    lines = [
        "# RepoForge AI — Coding Task Report",
        "",
        f"**Repository:** {_sanitize_markdown_inline(report.get('repository', 'Unknown'))}",
        f"**Pipeline status:** {pipeline_status}",
        "",
        "## Repository Intelligence",
        "",
        f"- Languages: {languages}",
        f"- Frameworks: {frameworks}",
        f"- Candidate source files: {context.get('candidate_files', 0)}",
        f"- Test files: {context.get('test_files', 0)}",
        "",
        "## Generation Summary",
        "",
        f"- Requested tasks: {generation.get('requested_count', 0)}",
        f"- Generated tasks: {generation.get('generated_count', 0)}",
        f"- Verified tasks: {generation.get('verified_count', 0)}",
        f"- Rejected tasks: {generation.get('rejected_count', 0)}",
        f"- Verification success rate: {generation.get('verification_success_rate', 0.0)}%",
        f"- Average quality score (verified tasks): {generation.get('average_quality_score', 0)}",
        f"- Average quality score (all generated): {all_gen_avg}",
        f"- Quality grade: {_sanitize_markdown_inline(generation.get('quality_grade', 'unrated'))}",
        f"- Semantic diversity score: {generation.get('diversity', {}).get('score', 0.0)}",
        f"- Grade distribution: {grade_dist}",
        f"- Category distribution: {cat_dist}",
        "",
        "## Generated Tasks",
        "",
    ]

    for index, task in enumerate(tasks, start=1):
        lines.extend(
            [
                f"### {index}. {_sanitize_markdown_inline(task.get('title', 'Untitled task'))}",
                "",
                f"- **Task ID:** {_sanitize_markdown_inline(task.get('task_id', 'N/A'))}",
                f"- **Difficulty:** {_sanitize_markdown_inline(task.get('difficulty', 'N/A'))}",
                f"- **Category:** {_sanitize_markdown_inline(task.get('category', 'N/A'))}",
                f"- **Quality score:** {task.get('quality_score', 'N/A')}",
                (
                    "- **Quality grade:** "
                    f"{_sanitize_markdown_inline(task.get('quality_grade', 'N/A'))}"
                ),
                "",
                _sanitize_markdown_block(task.get("description", "No description available.")),
                "",
                "**Relevant files**",
                "",
            ]
        )

        for path in task.get("relevant_files", []):
            lines.append(f"- `{_escape_inline_code(path)}`")

        lines.extend(["", "**Requirements**", ""])

        for requirement in task.get("requirements", []):
            lines.append(f"- {_sanitize_markdown_inline(requirement)}")

        lines.extend(["", "**Acceptance criteria**", ""])

        for criterion in task.get("acceptance_criteria", []):
            if isinstance(criterion, dict):
                description = criterion.get("description", "")
            else:
                description = str(criterion)

            lines.append(f"- {_sanitize_markdown_inline(description)}")

        lines.extend(["", "**Test scenarios**", ""])

        for scenario in task.get("test_scenarios", []):
            lines.append(f"- {_sanitize_markdown_inline(scenario)}")

        recommendations = task.get("quality_recommendations", [])

        if recommendations:
            lines.extend(["", "**Quality recommendations**", ""])

            for recommendation in recommendations:
                lines.append(f"- {_sanitize_markdown_inline(recommendation)}")

        lines.append("")

    validation_status = _sanitize_markdown_inline(generation.get("validation_status", "Unknown"))
    lines.extend(
        [
            "## Validation Summary",
            "",
            f"- Validation status: {validation_status}",
        ]
    )

    validation = generation.get("validation", {})
    lines.append(f"- Validation passed: {validation.get('passed', 'N/A')}")

    rejected_tasks = generation.get("rejected_tasks", [])
    duplicate_pairs = validation.get("duplicate_pairs", [])
    if rejected_tasks or duplicate_pairs:
        lines.extend(["", "## Rejected Tasks", ""])
        for rejected in rejected_tasks:
            tid = _sanitize_markdown_inline(rejected.get("task_id") or "Unknown")
            title = rejected.get("title")
            safe_title = _sanitize_markdown_inline(title) if title else ""
            header = f"- **{tid}**" + (f" ({safe_title})" if safe_title else "")
            lines.append(header)
            for err in rejected.get("errors", []):
                lines.append(f"  - Error: {_sanitize_markdown_inline(err)}")
            dup = rejected.get("duplicate_of")
            if isinstance(dup, dict):
                sim_to = _escape_inline_code(dup.get("similar_to"))
                sim_val = dup.get("similarity")
                lines.append(f"  - Duplicate of: `{sim_to}` (similarity: {sim_val})")
        for pair in duplicate_pairs:
            if not any(r.get("task_id") == pair.get("task_id") for r in rejected_tasks):
                tid = _escape_inline_code(pair.get("task_id"))
                sim_to = _escape_inline_code(pair.get("similar_to"))
                sim_val = pair.get("similarity")
                lines.append(
                    f"- Duplicate pair: `{tid}` similar to `{sim_to}` (similarity: {sim_val})"
                )

    unsupported = context.get("unsupported_analysis", [])
    if unsupported:
        lines.extend(["", "## Analysis Limitations & Warnings", ""])
        for item in unsupported:
            path = _escape_inline_code(item.get("path", "unknown"))
            lang = _sanitize_markdown_inline(item.get("language", "Unknown"))
            reason = _sanitize_markdown_inline(item.get("reason", ""))
            lines.append(f"- `{path}` ({lang}): {reason}")

    lines.append("")
    lines.append("---")
    lines.append("*Generated by RepoForge AI.*")

    _safe_write_text(
        output_file,
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    return output_file


def export_report(
    report: dict[str, Any],
    output_directory: str | Path,
) -> dict[str, str]:
    """Export JSON and Markdown reports."""

    _prepare_output_file(output_directory, "tasks.json")
    _prepare_output_file(output_directory, "report.md")
    json_file = export_json(report, output_directory)
    markdown_file = export_markdown(report, output_directory)

    return {
        "json": str(json_file.resolve()),
        "markdown": str(markdown_file.resolve()),
    }
