import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from uuid import uuid4

from repoforge.intelligence.file_discovery import IGNORED_DIRS, is_within_root
from repoforge.scorer import score_tasks
from repoforge.task_generation.difficulty import assess_difficulty
from repoforge.task_generation.diversity import (
    calculate_diversity_score,
    find_similar_tasks,
)
from repoforge.task_generation.evidence_detector import (
    detect_category_evidence,
)
from repoforge.task_generation.schemas import (
    CodingTask,
    Difficulty,
)
from repoforge.validator import validate_tasks

TASK_TEMPLATES = [
    {
        "category": "feature",
        "title": "Extend functionality in {file}",
        "description": (
            "Implement a meaningful extension to the existing "
            "functionality in {file}. Preserve existing behavior "
            "while adding clearly defined and testable capabilities."
        ),
        "requirements": [
            "Inspect the existing implementation before making changes.",
            "Implement the extension without breaking existing behavior.",
            "Keep the implementation consistent with the repository architecture.",
        ],
        "criteria": [
            "The new functionality works correctly with valid inputs.",
            "Existing functionality continues to work as expected.",
        ],
        "scenarios": [
            "Verify the new functionality using valid input.",
            "Verify that existing behavior remains unchanged.",
        ],
    },
    {
        "category": "bug_fix",
        "title": "Fix error handling in {file}",
        "description": (
            "Review the error-handling behavior in {file} and improve "
            "how unexpected or invalid inputs are handled. Ensure "
            "failures are predictable and do not cause unintended behavior."
        ),
        "requirements": [
            "Identify potential failure cases in the existing implementation.",
            "Handle invalid inputs and expected exceptions safely.",
            "Preserve the existing public interface.",
        ],
        "criteria": [
            "Invalid inputs produce predictable error behavior.",
            "Valid inputs continue to work without regressions.",
        ],
        "scenarios": [
            "Test the implementation with invalid input.",
            "Test normal execution after the error-handling changes.",
        ],
    },
    {
        "category": "refactoring",
        "title": "Refactor implementation in {file}",
        "description": (
            "Improve the internal structure of {file} to make the "
            "implementation easier to understand and maintain, "
            "without changing its externally observable behavior."
        ),
        "requirements": [
            "Identify duplicated or unnecessarily complex logic.",
            "Improve readability and organization.",
            "Maintain existing function and class behavior.",
        ],
        "criteria": [
            "The refactored implementation preserves existing behavior.",
            "The updated code is easier to maintain and understand.",
        ],
        "scenarios": [
            "Run existing tests against the refactored implementation.",
            "Verify important functions retain their expected behavior.",
        ],
    },
    {
        "category": "api",
        "title": "Improve API behavior using {file}",
        "description": (
            "Review the API-related implementation in {file} and "
            "improve its handling of requests and responses. Keep "
            "the behavior consistent with existing application conventions."
        ),
        "requirements": [
            "Inspect existing request and response handling.",
            "Ensure invalid requests are handled consistently.",
            "Preserve compatibility with existing API behavior.",
        ],
        "criteria": [
            "Valid requests receive the expected responses.",
            "Invalid requests produce appropriate error responses.",
        ],
        "scenarios": [
            "Test a valid request.",
            "Test an invalid request and verify its error response.",
        ],
    },
    {
        "category": "security",
        "title": "Strengthen input safety in {file}",
        "description": (
            "Review {file} for input-handling risks and strengthen "
            "its validation and defensive checks. Ensure untrusted "
            "input cannot trigger unintended application behavior."
        ),
        "requirements": [
            "Identify inputs that require validation.",
            "Reject or safely handle malformed input.",
            "Avoid exposing sensitive implementation details in errors.",
        ],
        "criteria": [
            "Malformed input is safely rejected or handled.",
            "Valid application behavior is preserved.",
        ],
        "scenarios": [
            "Test malformed or unexpected input.",
            "Test normal behavior with valid input.",
        ],
    },
    {
        "category": "performance",
        "title": "Optimize processing in {file}",
        "description": (
            "Review the implementation in {file} and identify "
            "opportunities to reduce unnecessary processing or "
            "resource usage without changing expected results."
        ),
        "requirements": [
            "Identify an avoidable performance bottleneck.",
            "Improve the implementation without changing its output.",
            "Avoid introducing unnecessary dependencies.",
        ],
        "criteria": [
            "The optimized implementation produces the expected results.",
            "The changes do not introduce functional regressions.",
        ],
        "scenarios": [
            "Test normal processing with representative input.",
            "Compare behavior before and after the optimization.",
        ],
    },
]

SUPPORTED_CATEGORIES: tuple[str, ...] = tuple(
    str(template["category"]) for template in TASK_TEMPLATES
)


def _normalize_task(task: Mapping[str, Any] | CodingTask) -> dict[str, Any]:
    """Convert an existing task into a JSON-compatible dictionary."""
    if isinstance(task, CodingTask):
        dumped = task.model_dump(mode="json")
        if not isinstance(dumped, dict):
            raise TypeError("Expected dictionary from CodingTask.model_dump()")
        return dumped

    return dict(task)


def _select_target_details(
    candidate: Mapping[str, Any],
    index: int,
    finding: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Select a real function, class, method, interface, or struct using AST metadata."""

    functions = candidate.get("function_details", [])
    classes = candidate.get("class_details", [])
    interfaces = candidate.get("interfaces", [])
    structs = candidate.get("structs", [])

    targets: list[dict[str, Any]] = []

    if isinstance(functions, Sequence) and not isinstance(functions, (str, bytes)):
        for function in functions:
            if isinstance(function, Mapping) and function.get("name"):
                targets.append({"kind": "function", **dict(function)})

    if isinstance(classes, Sequence) and not isinstance(classes, (str, bytes)):
        for cls in classes:
            if not isinstance(cls, Mapping) or not cls.get("name"):
                continue
            cls_name = cls.get("name")
            targets.append({"kind": "class", **dict(cls)})
            method_details = cls.get("method_details", [])
            if isinstance(method_details, Sequence) and not isinstance(
                method_details, (str, bytes)
            ):
                for method in method_details:
                    if isinstance(method, Mapping) and method.get("name"):
                        method_entry: dict[str, Any] = {"kind": "method", **dict(method)}
                        if (
                            isinstance(cls_name, str)
                            and cls_name
                            and not method_entry.get("parent_class")
                        ):
                            method_entry["parent_class"] = cls_name
                        targets.append(method_entry)

    if isinstance(interfaces, Sequence) and not isinstance(interfaces, (str, bytes)):
        for interface in interfaces:
            if isinstance(interface, Mapping) and interface.get("name"):
                targets.append({"kind": "interface", **dict(interface)})

    if isinstance(structs, Sequence) and not isinstance(structs, (str, bytes)):
        for struct in structs:
            if isinstance(struct, Mapping) and struct.get("name"):
                targets.append({"kind": "struct", **dict(struct)})

    if finding is not None:
        target_symbol = finding.get("target_symbol")
        if not target_symbol:
            return None

        finding_parent = finding.get("parent_class")
        matched: dict[str, Any] | None = None
        if isinstance(finding_parent, str) and finding_parent:
            matched = next(
                (
                    item
                    for item in targets
                    if item.get("name") == target_symbol
                    and item.get("parent_class") == finding_parent
                ),
                None,
            )
        if matched is None:
            matched = next(
                (item for item in targets if item.get("name") == target_symbol),
                None,
            )
        if matched is None:
            return None
        result = dict(matched)
        if isinstance(finding_parent, str) and finding_parent and not result.get("parent_class"):
            result["parent_class"] = finding_parent
        return result

    if not targets:
        return None

    return targets[index % len(targets)]


_MAX_DOCSTRING_CHARS = 400
_MAX_EVIDENCE_ITEM_CHARS = 240

_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]\s*(?:'[^']*'|\"[^\"]*\"|[^\s,;)'\"]+)"
)
_BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_URL_CREDENTIALS_RE = re.compile(r"(?i)(https?://)([^/\s:@]+):([^/\s@]+)@")
_ENDPOINT_LINE_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|ANY)\s+(/[^\s,;]*)\b")


def _redact_secrets(text: str) -> str:
    """Redact secret-like credentials and tokens from untrusted repository text."""
    redacted = _URL_CREDENTIALS_RE.sub(r"\1[REDACTED]:[REDACTED]@", text)
    redacted = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", redacted)
    redacted = _SECRET_KV_RE.sub(r"\1=[REDACTED]", redacted)
    return redacted


def _cap_text(text: str, max_chars: int) -> str:
    """Cap text length cleanly with an ellipsis."""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3].rstrip() + "..."


def _sanitize_untrusted_text(text: str, max_chars: int | None = None) -> str:
    """Redact secrets and optionally cap untrusted text length."""
    cleaned = _redact_secrets(text)
    if max_chars is not None:
        cleaned = _cap_text(cleaned, max_chars)
    return cleaned


def _build_target_context(
    target: Mapping[str, Any],
) -> str:
    """Build a task context using only metadata discovered by the AST."""

    name = str(target["name"])
    kind = str(target["kind"])
    parent_class = target.get("parent_class")

    if isinstance(parent_class, str) and parent_class.strip():
        context = f"Target {kind}: `{parent_class}.{name}` (parent class: `{parent_class}`)."
    else:
        context = f"Target {kind}: `{name}`."

    if target.get("async"):
        context += " Asynchronous callable."

    start = target.get("line")
    end = target.get("end_line")

    if isinstance(start, int) and isinstance(end, int):
        context += f" Its implementation spans lines {start}-{end}."

    parameters = target.get("parameters", [])

    if parameters:
        context += " Discovered parameters: " + ", ".join(str(item) for item in parameters) + "."

    return_annotation = target.get("return_annotation")
    if isinstance(return_annotation, str) and return_annotation.strip():
        context += f" Return annotation: {return_annotation.strip()}."

    decorators = target.get("decorators", [])
    if isinstance(decorators, list) and decorators:
        decorator_items = [str(item) for item in decorators if item]
        if decorator_items:
            context += " Decorators: " + ", ".join(decorator_items) + "."

    nested_functions = target.get("nested_functions", [])
    if isinstance(nested_functions, list) and nested_functions:
        nested_items = [str(item) for item in nested_functions if item]
        if nested_items:
            context += " Nested functions: " + ", ".join(nested_items) + "."

    bases = target.get("bases", [])

    if bases:
        context += " Discovered base classes: " + ", ".join(str(item) for item in bases) + "."

    methods = target.get("methods", [])
    if kind == "class" and isinstance(methods, list) and methods:
        method_items = [str(item) for item in methods if item]
        if method_items:
            context += " Discovered methods: " + ", ".join(method_items) + "."

    docstring = target.get("docstring")

    if isinstance(docstring, str) and docstring.strip():
        cleaned_docstring = _sanitize_untrusted_text(
            docstring.strip(),
            max_chars=_MAX_DOCSTRING_CHARS,
        )
        context += f" Existing documentation: {cleaned_docstring}"

    return _redact_secrets(context)


def _order_diverse_opportunities(
    opportunities: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    remaining = [dict(item) for item in opportunities]
    ordered = []
    category_counts: dict[str, int] = {}
    file_counts: dict[str, int] = {}
    symbol_counts: dict[tuple[str, str], int] = {}

    while remaining:
        best_index = 0
        best_score = float("-inf")

        for index, opportunity in enumerate(remaining):
            candidate = opportunity.get("candidate", {})
            template = opportunity.get("template", {})
            finding = opportunity.get("finding") or {}
            category = str(template.get("category") or "")
            file_path = str(candidate.get("path", ""))
            target_symbol = finding.get("target_symbol")
            symbol_key = (file_path, str(target_symbol)) if target_symbol else None

            confidence = finding.get("confidence", 0.0)
            try:
                confidence = float(confidence)
            except (TypeError, ValueError):
                confidence = 0.0
            confidence = min(max(confidence, 0.0), 1.0)

            cat_seen = category_counts.get(category, 0)
            file_seen = file_counts.get(file_path, 0) if file_path else 0
            sym_seen = symbol_counts.get(symbol_key, 0) if symbol_key else 0

            score = confidence * 0.5
            score += 1.2 if cat_seen == 0 else -0.55 * cat_seen
            if file_path:
                score += 0.45 if file_seen == 0 else -0.25 * file_seen
            if symbol_key:
                score += 0.35 if sym_seen == 0 else -0.50 * sym_seen

            if score > best_score:
                best_score = score
                best_index = index

        selected = remaining.pop(best_index)
        candidate = selected.get("candidate", {})
        template = selected.get("template", {})
        finding = selected.get("finding") or {}
        category = str(template.get("category") or "")
        file_path = str(candidate.get("path", ""))
        target_symbol = finding.get("target_symbol")

        if category:
            category_counts[category] = category_counts.get(category, 0) + 1
        if file_path:
            file_counts[file_path] = file_counts.get(file_path, 0) + 1
        if target_symbol:
            sym_key = (file_path, str(target_symbol))
            symbol_counts[sym_key] = symbol_counts.get(sym_key, 0) + 1

        ordered.append(selected)

    return ordered


def _extract_endpoint_refs(
    api_endpoints: Sequence[Mapping[str, Any]] | None,
    target: Mapping[str, Any] | None,
    symbol: str | None,
    evidence_items: Sequence[str],
) -> list[str]:
    """Collect concrete 'METHOD /path' references from candidate, target, or evidence."""
    raw_endpoints: list[Mapping[str, Any]] = []
    if isinstance(api_endpoints, Sequence) and not isinstance(api_endpoints, (str, bytes)):
        raw_endpoints.extend(ep for ep in api_endpoints if isinstance(ep, Mapping))
    if target and isinstance(target.get("api_endpoints"), Sequence):
        raw_endpoints.extend(ep for ep in target["api_endpoints"] if isinstance(ep, Mapping))

    matching_symbol: list[str] = []
    all_endpoints: list[str] = []
    for ep in raw_endpoints:
        method = str(ep.get("method") or "ANY").strip().upper()
        route_path = str(ep.get("path") or "").strip()
        if not route_path:
            continue
        formatted = f"{method} {route_path}"
        all_endpoints.append(formatted)
        if symbol and ep.get("handler_symbol") == symbol:
            matching_symbol.append(formatted)

    selected = matching_symbol or all_endpoints
    if not selected:
        for item in evidence_items:
            match = _ENDPOINT_LINE_RE.search(item)
            if match:
                selected.append(f"{match.group(1).upper()} {match.group(2)}")

    return list(dict.fromkeys(selected))


def _format_signature_clause(target: Mapping[str, Any] | None) -> str:
    """Build a concise signature summary from discovered AST parameters and return annotation."""
    if not target:
        return ""
    raw_params = target.get("parameters", [])
    params = (
        [str(p).strip() for p in raw_params if str(p).strip()]
        if isinstance(raw_params, Sequence) and not isinstance(raw_params, (str, bytes))
        else []
    )
    return_ann = target.get("return_annotation")
    ret = return_ann.strip() if isinstance(return_ann, str) and return_ann.strip() else ""

    if params and ret:
        return f"accepting ({', '.join(params[:5])}) and returning `{ret}`"
    if params:
        return f"accepting ({', '.join(params[:5])})"
    if ret:
        return f"returning `{ret}`"
    return ""


def _summarize_evidence_ref(evidence_items: Sequence[str]) -> str | None:
    """Extract a concise, safe line/marker/sink reference from sanitized evidence items."""
    if not evidence_items:
        return None
    primary = evidence_items[0]
    line_match = re.search(r"\b[Ll]ine\s+(\d+)\b", primary)
    marker_match = re.search(
        r"\b(TODO|FIXME|XXX|HACK|NotImplementedError)\b",
        primary,
    )
    sink_match = re.search(
        r"\b(open|execute|executemany|subprocess\.\w+|os\.system|eval|exec|loads)\b",
        primary,
    )

    parts: list[str] = []
    if line_match:
        parts.append(f"line {line_match.group(1)}")
    if marker_match:
        parts.append(f"marker `{marker_match.group(1)}`")
    if sink_match:
        parts.append(f"call `{sink_match.group(1)}`")
    if parts:
        return " at ".join(parts) if len(parts) == 2 and line_match else ", ".join(parts)
    return None


def _build_evidence_task_content(
    category: str,
    file_path: str,
    file_name: str,
    target: Mapping[str, Any] | None,
    finding: Mapping[str, Any],
    related_test: str | None = None,
    api_endpoints: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    evidence_type = str(finding.get("evidence_type") or "repository_signal")
    evidence_key = evidence_type.lower()
    raw_rationale = str(
        finding.get("rationale")
        or "The repository analyzer identified a signal worth investigating."
    ).strip()
    rationale = _redact_secrets(raw_rationale)
    confidence = finding.get("confidence", 0.0)
    try:
        confidence = min(max(float(confidence), 0.0), 1.0)
    except (TypeError, ValueError):
        confidence = 0.0

    symbol = str(target.get("name")) if target and target.get("name") else None
    target_kind = str(target.get("kind", "symbol")) if target else "file"
    target_label = f"`{symbol}`" if symbol else f"`{file_name}`"
    target_context = _build_target_context(target) if target else ""

    raw_evidence_items = finding.get("evidence_items", [])
    if isinstance(raw_evidence_items, str):
        raw_evidence_items = [raw_evidence_items]
    if not isinstance(raw_evidence_items, Sequence):
        raw_evidence_items = []
    cleaned_evidence_items = [
        _sanitize_untrusted_text(item.strip(), max_chars=_MAX_EVIDENCE_ITEM_CHARS)
        for item in raw_evidence_items[:5]
        if isinstance(item, str) and item.strip()
    ]
    evidence_lines = [f"- {item}" for item in cleaned_evidence_items]
    evidence_text = "\n".join(evidence_lines) or (
        "- The analyzer identified a structural or source-level signal."
    )

    sig_clause = _format_signature_clause(target)
    sig_suffix = f" ({sig_clause})" if sig_clause else ""
    evidence_ref = _summarize_evidence_ref(cleaned_evidence_items)
    evidence_ref_suffix = f" ({evidence_ref})" if evidence_ref else ""
    endpoint_refs = _extract_endpoint_refs(
        api_endpoints=api_endpoints,
        target=target,
        symbol=symbol,
        evidence_items=cleaned_evidence_items,
    )
    endpoint_summary = ", ".join(f"`{ep}`" for ep in endpoint_refs[:2])

    if category == "feature":
        title = (
            f"Extend {symbol} with a defined behavior"
            if symbol
            else f"Define a testable enhancement for {file_name}"
        )
        objective = (
            f"Add one narrowly scoped, caller-visible capability around "
            f"{target_label}{sig_suffix}. Use the existing implementation, parameters, "
            f"and documentation to identify a suitable extension point. "
            "Before implementation, state the expected input and output "
            "behavior; do not invent undocumented product requirements."
        )
        requirements = [
            (
                f"Inspect the implementation and documented contract "
                f"of {target_label}{sig_suffix} in `{file_name}`{evidence_ref_suffix}."
            ),
            (
                f"Define one additional behavior for {target_label} with "
                "explicit inputs, outputs, and edge cases before coding."
            ),
            (
                f"Add focused tests for {target_label} and preserve "
                f"existing supported behavior in `{file_name}`."
            ),
        ]
        criteria = [
            f"The added behavior in {target_label} returns documented outputs for valid inputs.",
            (
                f"Automated tests for `{file_name}` verify the new behavior "
                f"in {target_label} and preserve existing behavior."
            ),
        ]
        scenarios = [
            (
                f"Invoke {target_label} in `{file_name}` with concrete "
                "valid input and assert the expected return value."
            ),
            (
                f"Update or extend `{related_test}` to test {target_label} with boundary "
                "and invalid inputs while confirming existing checks pass."
                if related_test
                else f"Invoke {target_label} with boundary or invalid input "
                f"and run existing `{file_name}` tests."
            ),
        ]
    elif category == "bug_fix":
        if "incomplete" in evidence_key or "marker" in evidence_key or "todo" in evidence_key:
            title = (
                f"Complete unfinished logic in {symbol}"
                if symbol
                else f"Resolve unfinished implementation in {file_name}"
            )
            objective = (
                f"Investigate the unfinished-implementation signal associated "
                f"with {target_label}{sig_suffix}. Determine the intended behavior from "
                "callers, tests, and documentation, then complete the missing "
                "path without changing unrelated behavior."
            )
        else:
            title = (
                f"Fix failure paths in {symbol}"
                if symbol
                else f"Make failure paths explicit in {file_name}"
            )
            objective = (
                f"Review failure paths associated with {target_label}{sig_suffix}. "
                "Identify a reproducible incorrect or undefined outcome, "
                "correct that specific behavior, and retain compatibility "
                "for valid inputs."
            )
        requirements = [
            (
                f"Trace {target_label}{sig_suffix} in `{file_name}`"
                f"{evidence_ref_suffix} through its callers and existing tests."
            ),
            (
                f"Define the expected behavior for the identified incomplete "
                f"or failing path in {target_label}."
            ),
            (
                f"Add a regression test for `{file_name}` that fails before "
                "the fix and passes after it."
            ),
        ]
        criteria = [
            (
                f"{target_label} in `{file_name}` returns the expected result "
                "or raises the documented error for the reproduced case."
            ),
            (
                f"A regression test covers {target_label}, and existing "
                f"`{file_name}` behavior is preserved."
            ),
        ]
        scenarios = [
            (
                f"Reproduce the incomplete or failing path in {target_label}"
                f"{evidence_ref_suffix} and assert the corrected outcome."
            ),
            (
                f"Update or extend `{related_test}` with regression tests for {target_label} "
                "and confirm valid-input cases pass."
                if related_test
                else f"Run valid-input and related regression tests for `{file_name}` "
                "to confirm no regressions."
            ),
        ]
    elif category == "refactoring":
        title = (
            f"Refactor {symbol} in {file_name}"
            if symbol
            else f"Restructure complex logic in {file_name}"
        )
        objective = (
            f"Refactor {target_label}{sig_suffix}, which the analyzer identified as "
            "structurally complex or unusually large. Separate cohesive "
            "responsibilities where useful, keep the public contract stable, "
            "and avoid behavior changes."
        )
        requirements = [
            (
                f"Map the responsibilities and observable behavior of {target_label}"
                f"{sig_suffix} in `{file_name}`{evidence_ref_suffix} before changing its structure."
            ),
            "Extract or simplify cohesive logic without introducing unnecessary abstractions.",
            "Keep public signatures, return values, exceptions, and side effects compatible.",
        ]
        criteria = [
            (
                f"The refactored {target_label} in `{file_name}` preserves its "
                "documented behavior and public interface."
            ),
            (
                f"Existing tests for `{file_name}` pass, with focused tests "
                f"covering any newly separated logic in {target_label}."
            ),
        ]
        scenarios = [
            (
                f"Run existing tests that exercise {target_label} in `{file_name}` "
                "before and after the refactor."
            ),
            (
                f"Update or extend `{related_test}` to test each extracted path of "
                f"{target_label} with valid and boundary inputs."
                if related_test
                else f"Test each extracted or reorganized path of {target_label} "
                "with valid and boundary inputs."
            ),
        ]
    elif category == "api":
        route_ref = endpoint_summary or f"API target {target_label}"
        title = (
            f"Specify request contract for {symbol}"
            if symbol
            else f"Strengthen API contract in {file_name}"
        )
        objective = (
            f"Make the request and response contract explicit for {route_ref}"
            f"{sig_suffix}. Follow the repository's existing conventions "
            "for validation, status codes, response structure, and error decisions."
        )
        requirements = [
            (
                f"Inspect the route registration and current request/response "
                f"behavior for {route_ref} ({target_label}) in `{file_name}`"
                f"{evidence_ref_suffix}."
            ),
            (f"Define required, optional, malformed, and boundary request fields for {route_ref}."),
            (
                f"Add route-level tests for {route_ref} covering successful "
                "and unsuccessful requests."
            ),
        ]
        criteria = [
            (
                f"Valid requests to {route_ref} via {target_label} return the "
                "expected status code and response structure."
            ),
            (
                f"Missing or malformed request data to {route_ref} raises "
                "or returns a consistent client error."
            ),
        ]
        scenarios = [
            (
                f"Send a valid request to {route_ref} ({target_label} in `{file_name}`) "
                "and assert its status code and response body."
            ),
            (
                f"Update or extend `{related_test}` to send missing and malformed fields "
                f"to {route_ref} and assert the error response."
                if related_test
                else f"Send requests with missing and malformed fields to {route_ref} "
                "and assert the error response."
            ),
        ]
    elif category == "security":
        if "sensitive" in evidence_key or "operation" in evidence_key:
            title = (
                f"Review sensitive operation in {symbol}"
                if symbol
                else f"Review sensitive operations in {file_name}"
            )
            objective = (
                f"Review the sensitive-operation signal associated with "
                f"{target_label}{sig_suffix}. Trace whether untrusted data can reach the "
                "operation, identify the applicable trust boundary, and add "
                "defenses only where the code path requires them. The signal "
                "is not proof of an exploitable vulnerability."
            )
        else:
            title = (
                f"Define input validation for {symbol}"
                if symbol
                else f"Define input validation in {file_name}"
            )
            objective = (
                f"Review the input boundary associated with {target_label}{sig_suffix}. "
                "Document accepted input shapes and define predictable rules "
                "for missing, malformed, and unexpected values. Do not assume "
                "the presence of an input boundary proves a vulnerability."
            )
        requirements = [
            (
                f"Trace the input or sensitive operation in {target_label}{sig_suffix}"
                f"{evidence_ref_suffix} to determine whether the data is trusted."
            ),
            (
                "Define validation and safe failure behavior consistent with "
                "the application's existing contract."
            ),
            "Add tests for malformed or hostile input and for valid input.",
        ]
        criteria = [
            (
                f"Untrusted or malformed input to {target_label} in `{file_name}` "
                "is rejected safely at the relevant boundary."
            ),
            (
                f"Tests for {target_label} verify safe failure behavior "
                "while preserving supported valid-input behavior."
            ),
        ]
        scenarios = [
            (
                f"Exercise {target_label} in `{file_name}`{evidence_ref_suffix} with "
                "malformed or hostile input and verify safe rejection."
            ),
            (
                f"Update or extend `{related_test}` to exercise {target_label} with "
                "valid and malformed inputs."
                if related_test
                else f"Exercise {target_label} in `{file_name}` with valid input "
                "and verify normal behavior is preserved."
            ),
        ]
    elif category == "performance":
        if "loop" in evidence_key or "complex" in evidence_key:
            title = (
                f"Evaluate nested-loop cost in {symbol}"
                if symbol
                else f"Evaluate nested-loop cost in {file_name}"
            )
            objective = (
                f"Evaluate the nested-loop signal associated with {target_label}{sig_suffix}. "
                "Determine whether the loop structure causes avoidable work for "
                "realistic input sizes before changing the implementation. "
                "Do not assume nested loops alone prove a performance bottleneck."
            )
        else:
            title = (
                f"Measure processing cost in {symbol}"
                if symbol
                else f"Measure processing cost in {file_name}"
            )
            objective = (
                f"Profile the processing path associated with {target_label}{sig_suffix}, "
                "identify measurable repeated work, and optimize only where "
                "measurements justify a change."
            )
        requirements = [
            (
                f"Identify realistic input sizes and expected outputs for "
                f"{target_label}{sig_suffix} in `{file_name}`{evidence_ref_suffix}."
            ),
            "Measure or otherwise substantiate the suspected repeated work.",
            "If a bottleneck is confirmed, reduce unnecessary work without changing results.",
        ]
        criteria = [
            (
                "A benchmark or repeatable measurement records the baseline and "
                f"optimization effect for {target_label} in `{file_name}`."
            ),
            (
                f"{target_label} in `{file_name}` produces equivalent results "
                "for typical and boundary inputs."
            ),
        ]
        scenarios = [
            (f"Measure {target_label} in `{file_name}` with small and realistic larger inputs."),
            (
                f"Update or extend `{related_test}` to verify output equivalence "
                f"and performance measurements for {target_label}."
                if related_test
                else f"Compare output correctness and performance measurements of "
                f"{target_label} before and after any change."
            ),
        ]
    else:
        title = f"Investigate repository signal in {file_name}"
        objective = (
            f"Investigate the analyzer signal for {target_label}{sig_suffix}, confirm "
            "whether it represents an actionable change, and implement "
            "only a change supported by repository behavior and tests."
        )
        requirements = [
            (
                f"Inspect {target_label}{sig_suffix} in `{file_name}`"
                f"{evidence_ref_suffix} and its callers."
            ),
            "Confirm the signal against documented behavior and existing tests.",
            "Add focused tests for any implemented change.",
        ]
        criteria = [
            (
                "The investigation records a reproducible finding or explains "
                "why no code change is warranted."
            ),
            "Any implemented change is covered by automated tests and preserves existing behavior.",
        ]
        scenarios = [
            f"Reproduce the reported signal for {target_label} using the relevant code path.",
            (
                f"Update or extend `{related_test}` to run focused regression "
                "tests after any change."
                if related_test
                else "Run focused regression tests after any change."
            ),
        ]

    test_ref_line = f"Related test file: {related_test}\n" if related_test else ""
    description = (
        f"{objective}\n\n"
        f"Repository evidence:\n"
        f"Category: {category}\n"
        f"Evidence type: {evidence_type}\n"
        f"Source file: {file_path}\n"
        f"{test_ref_line}"
        f"Reason: {rationale}\n"
        f"Confidence: {confidence:.2f}\n"
        f"Target kind: {target_kind}\n"
        f"{target_context}\n"
        f"Evidence details:\n{evidence_text}\n\n"
        "Treat analyzer output as a lead to investigate, not as proof of a "
        "defect, vulnerability, or bottleneck. Confirm the behavior in the "
        "surrounding code and tests before deciding on implementation."
    )

    return {
        "title": title[:120],
        "description": description,
        "requirements": requirements,
        "criteria": criteria,
        "scenarios": scenarios,
    }


def _build_template_task_content(
    template: Mapping[str, Any],
    file_path: str,
    target: Mapping[str, Any] | None,
) -> dict[str, Any]:
    file_name = file_path.replace("\\", "/").rsplit("/", 1)[-1]
    if target:
        symbol = str(target.get("name", ""))
        title_actions = {
            "feature": f"Extend {symbol} in {file_name}",
            "bug_fix": f"Harden error handling in {symbol}",
            "refactoring": f"Refactor {symbol} in {file_name}",
            "api": f"Improve API behavior in {symbol}",
            "security": f"Strengthen input safety in {symbol}",
            "performance": f"Optimize processing in {symbol}",
        }
        title = title_actions.get(template["category"], f"Improve {symbol} in {file_name}")
        description = (
            f"{template['description'].format(file=file_path)}\n\n"
            f"Repository evidence: {_build_target_context(target)}\n"
            "Inspect the surrounding code and existing tests before deciding "
            "on implementation details. Do not assume undocumented behavior."
        )
    else:
        title = template["title"].format(file=file_name)
        description = template["description"].format(file=file_path)

    return {
        "title": title[:120],
        "description": description,
        "requirements": list(template["requirements"]),
        "criteria": list(template["criteria"]),
        "scenarios": list(template["scenarios"]),
    }


def generate_tasks(
    repository_context: Mapping[str, Any],
    count: int = 5,
    existing_tasks: Sequence[Mapping[str, Any] | CodingTask] | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """
    Generate structured coding tasks from repository context.

    Returns generated tasks with difficulty, category, duplicate
    detection, diversity, independent validation, and quality scores.
    """

    if not isinstance(count, int) or isinstance(count, bool):
        raise ValueError("count must be an integer")

    if not 1 <= count <= len(TASK_TEMPLATES):
        raise ValueError(f"count must be between 1 and {len(TASK_TEMPLATES)}")

    templates_by_category = {template["category"]: template for template in TASK_TEMPLATES}
    if category is not None and category not in templates_by_category:
        raise ValueError(
            f"Unsupported task category: {category!r}. "
            f"Supported categories: {', '.join(SUPPORTED_CATEGORIES)}"
        )

    candidate_files = repository_context.get("candidate_files", [])

    if not candidate_files:
        raise ValueError("Repository context must contain candidate source files")

    existing = [_normalize_task(task) for task in (existing_tasks or [])]

    generated: list[dict[str, Any]] = []
    skipped_duplicates = 0

    evidence_mode = any(
        "source_excerpt" in candidate or "function_details" in candidate
        for candidate in candidate_files
    )

    opportunities = []

    if evidence_mode:
        for candidate in candidate_files:
            file_path = candidate.get("path")

            if not file_path:
                continue

            for finding in detect_category_evidence(candidate):
                finding_category = str(finding.get("category") or "")
                if category is not None and finding_category != category:
                    continue
                template = templates_by_category.get(finding_category)

                if template is None:
                    continue

                opportunities.append(
                    {
                        "candidate": candidate,
                        "template": template,
                        "finding": finding,
                    }
                )

    if not opportunities:
        evidence_mode = False

        if category is not None:
            selected_template = templates_by_category[category]
            for index in range(count):
                candidate = candidate_files[index % len(candidate_files)]
                opportunities.append(
                    {
                        "candidate": candidate,
                        "template": selected_template,
                        "finding": None,
                    }
                )
        else:
            for index, template in enumerate(TASK_TEMPLATES):
                candidate = candidate_files[index % len(candidate_files)]

                opportunities.append(
                    {
                        "candidate": candidate,
                        "template": template,
                        "finding": None,
                    }
                )

    ordered_opportunities = (
        _order_diverse_opportunities(opportunities) if evidence_mode else opportunities
    )

    for opportunity in ordered_opportunities:
        if len(generated) >= count:
            break

        candidate = opportunity["candidate"]
        template = opportunity["template"]
        finding = opportunity["finding"]
        file_path = candidate.get("path")

        if not file_path:
            continue

        file_name = file_path.replace("\\", "/").rsplit("/", 1)[-1]
        category = template["category"]
        target = _select_target_details(candidate, len(generated), finding=finding)
        related_test = _select_related_test_file(
            candidate,
            repository_context.get("test_file_details", []),
        )

        if finding:
            task_content = _build_evidence_task_content(
                category=category,
                file_path=file_path,
                file_name=file_name,
                target=target,
                finding=finding,
                related_test=related_test,
                api_endpoints=candidate.get("api_endpoints"),
            )
        else:
            task_content = _build_template_task_content(
                template=template,
                file_path=file_path,
                target=target,
            )

        candidate_language = candidate.get("language")
        if (
            isinstance(candidate_language, str)
            and candidate_language
            and candidate_language != "Python"
        ):
            task_content["requirements"] = list(task_content["requirements"]) + [
                (
                    f"Keep {candidate_language} module exports, types, and interfaces "
                    "consistent with the repository."
                )
            ]

        title = task_content["title"]
        description = task_content["description"]

        relevant_files = [file_path]
        if related_test:
            relevant_files.append(related_test)

        raw_local_deps = candidate.get("local_dependencies", [])
        if isinstance(raw_local_deps, Sequence) and not isinstance(raw_local_deps, (str, bytes)):
            repo_root_raw = repository_context.get("repository_path")
            repo_root = (
                Path(repo_root_raw).resolve()
                if isinstance(repo_root_raw, str) and repo_root_raw
                else None
            )
            known_candidate_paths = {
                str(item.get("path", "")).replace("\\", "/")
                for item in candidate_files
                if isinstance(item, Mapping) and item.get("path")
            }
            added_deps = 0
            for dep in raw_local_deps:
                if added_deps >= 2:
                    break
                if not isinstance(dep, str) or not dep.strip():
                    continue
                dep_norm = dep.strip().replace("\\", "/")
                dep_path = Path(dep_norm)
                if (
                    PureWindowsPath(dep_norm).drive
                    or PurePosixPath(dep_norm).is_absolute()
                    or dep_path.is_absolute()
                    or ".." in dep_path.parts
                    or any(part in IGNORED_DIRS for part in dep_path.parts)
                ):
                    continue
                if repo_root is not None:
                    candidate_dep_path = repo_root / dep_path
                    if (
                        not is_within_root(candidate_dep_path, repo_root)
                        or not candidate_dep_path.is_file()
                    ):
                        continue
                elif dep_norm not in known_candidate_paths:
                    continue
                if dep_norm not in relevant_files:
                    relevant_files.append(dep_norm)
                    added_deps += 1

        base_commit = repository_context.get("base_commit")
        task_data = {
            "task_id": f"RF-{uuid4().hex[:8]}",
            "title": title,
            "description": description,
            "difficulty": Difficulty.EASY.value,
            "relevant_files": list(dict.fromkeys(relevant_files)),
            "requirements": task_content["requirements"],
            "acceptance_criteria": [{"description": item} for item in task_content["criteria"]],
            "test_scenarios": task_content["scenarios"],
            "base_commit": base_commit if isinstance(base_commit, str) and base_commit else None,
        }

        difficulty_result = assess_difficulty(task_data)
        task_data["difficulty"] = difficulty_result["difficulty"]

        validated_task = CodingTask.model_validate(task_data)
        task_dict = validated_task.model_dump(mode="json")

        comparison_pool = existing + generated
        duplicates = find_similar_tasks(task_dict, comparison_pool)

        if duplicates:
            skipped_duplicates += 1
            continue

        generated_task = {
            **task_dict,
            "category": category,
            "difficulty_assessment": difficulty_result,
        }

        if finding:
            raw_ev_items = finding.get("evidence_items", [])
            if isinstance(raw_ev_items, str):
                raw_ev_items = [raw_ev_items]
            sanitized_ev_items = [
                _sanitize_untrusted_text(item.strip(), max_chars=_MAX_EVIDENCE_ITEM_CHARS)
                for item in (
                    raw_ev_items
                    if isinstance(raw_ev_items, Sequence) and not isinstance(raw_ev_items, bytes)
                    else []
                )
                if isinstance(item, str) and item.strip()
            ]
            raw_rationale = finding.get("rationale")
            sanitized_rationale = (
                _redact_secrets(raw_rationale) if isinstance(raw_rationale, str) else raw_rationale
            )
            generated_task["evidence"] = {
                "evidence_type": finding.get("evidence_type"),
                "source_path": finding.get("source_path", file_path),
                "target_symbol": finding.get("target_symbol"),
                "confidence": finding.get("confidence"),
                "rationale": sanitized_rationale,
                "evidence_items": sanitized_ev_items,
            }

        generated.append(generated_task)

    diversity = calculate_diversity_score(generated)

    repository_path = repository_context.get("repository_path")

    if repository_path:
        validation = validate_tasks(
            tasks=generated,
            repository_path=repository_path,
        )

        validation_status = "completed"

        generated_by_id = {task["task_id"]: task for task in generated}
        duplicate_by_id = {pair["task_id"]: pair for pair in validation.get("duplicate_pairs", [])}

        verified_tasks = []
        for result in validation["results"]:
            if not result["passed"]:
                continue
            v_task = dict(result["validated_task"])
            source_task = generated_by_id.get(v_task.get("task_id"), {})
            if "category" in source_task:
                v_task["category"] = source_task["category"]
            if "difficulty_assessment" in source_task:
                v_task["difficulty_assessment"] = source_task["difficulty_assessment"]
            if "evidence" in source_task:
                v_task["evidence"] = source_task["evidence"]
            verified_tasks.append(v_task)

        rejected_tasks = []
        for result in validation["results"]:
            if result["passed"]:
                continue
            tid = result["task_id"]
            source_task = generated_by_id.get(tid, {})
            rejected_entry = {
                "task_id": tid,
                "title": source_task.get("title"),
                "category": source_task.get("category"),
                "errors": result["errors"],
                "warnings": result["warnings"],
            }
            if tid in duplicate_by_id:
                rejected_entry["duplicate_of"] = duplicate_by_id[tid]
            rejected_tasks.append(rejected_entry)

    else:
        validation = {
            "total_tasks": 0,
            "passed": 0,
            "failed": 0,
            "success_rate": 0.0,
            "duplicate_pairs": [],
            "all_passed": False,
            "results": [],
            "message": (
                "Independent validation was skipped because repository_path was not provided."
            ),
        }

        validation_status = "skipped"
        verified_tasks = []
        rejected_tasks = []

    quality_report = score_tasks(
        tasks=generated,
        repository_context=dict(repository_context),
    )

    if validation_status == "completed":
        verified_quality_report = score_tasks(
            tasks=verified_tasks,
            repository_context=dict(repository_context),
        )
        primary_quality_report = verified_quality_report
        verification_success_rate = validation.get("success_rate", 0.0)
    else:
        verified_quality_report = score_tasks(
            tasks=[],
            repository_context=dict(repository_context),
        )
        primary_quality_report = quality_report
        verification_success_rate = 0.0

    quality_by_id = {result["task_id"]: result for result in quality_report["results"]}

    for task in generated:
        quality = quality_by_id.get(task["task_id"])

        if quality:
            task["quality_score"] = quality["overall_score"]
            task["quality_grade"] = quality["grade"]
            task["quality_recommendations"] = quality["recommendations"]

    verified_by_id = {result["task_id"]: result for result in verified_quality_report["results"]}
    for task in verified_tasks:
        quality = verified_by_id.get(task.get("task_id")) or quality_by_id.get(task.get("task_id"))

        if quality:
            task["quality_score"] = quality["overall_score"]
            task["quality_grade"] = quality["grade"]
            task["quality_recommendations"] = quality["recommendations"]

    recommendations = [
        {
            "task_id": result["task_id"],
            "recommendation": recommendation,
        }
        for result in quality_report["results"]
        for recommendation in result["recommendations"]
    ]

    return {
        "repository": repository_context.get("repository", "unknown"),
        "requested_count": count,
        "generated_count": len(generated),
        "generation_mode": ("evidence_driven" if evidence_mode else "legacy_templates"),
        "evidence_opportunities": len(opportunities),
        "skipped_duplicates": skipped_duplicates,
        "tasks": generated,
        "diversity": diversity,
        "validation_status": validation_status,
        "validation": validation,
        "verification_success_rate": verification_success_rate,
        "verified_count": len(verified_tasks),
        "verified_tasks": verified_tasks,
        "rejected_count": len(rejected_tasks),
        "rejected_tasks": rejected_tasks,
        "quality_report": quality_report,
        "verified_quality_report": verified_quality_report,
        "all_generated_average_quality_score": quality_report["average_score"],
        "average_quality_score": primary_quality_report["average_score"],
        "quality_grade": primary_quality_report["grade"],
        "grade_distribution": primary_quality_report.get("grade_distribution", {}),
        "category_distribution": (
            verified_quality_report.get("category_distribution", {})
            if validation_status == "completed"
            else diversity.get("category_distribution", {})
        ),
        "task_quality_scores": quality_report["results"],
        "recommendations": recommendations,
    }


def _select_related_test_file(
    candidate: Mapping[str, Any],
    test_file_details: Sequence[Mapping[str, Any]],
) -> str | None:
    """Select a test file using filename, import, and symbol evidence."""

    source_path = str(candidate.get("path", "")).replace("\\", "/")
    source_stem = Path(source_path).stem.lower()

    if not source_stem or not test_file_details:
        return None

    source_parts = list(Path(source_path).with_suffix("").parts)

    if source_parts and source_parts[0].lower() in {"src", "lib"}:
        source_parts = source_parts[1:]

    source_module = ".".join(source_parts).lower()

    candidate_functions = {str(name).lower() for name in candidate.get("functions", []) if name}
    for cls in candidate.get("class_details", []):
        if isinstance(cls, Mapping) and isinstance(cls.get("methods"), list):
            for method_name in cls["methods"]:
                if method_name:
                    candidate_functions.add(str(method_name).lower())

    candidate_classes = {str(name).lower() for name in candidate.get("classes", []) if name}

    matches = []

    for test in test_file_details:
        test_path = str(test.get("path", ""))
        test_name = Path(test_path).name.lower()

        imports = {
            str(module).replace("/", ".").lower() for module in test.get("imports", []) if module
        }

        source_excerpt = str(test.get("source_excerpt", ""))

        score = 0

        if test_name in {
            f"test_{source_stem}.py",
            f"{source_stem}_test.py",
            f"{source_stem}_test.go",
            f"{source_stem}test.java",
            f"{source_stem}tests.java",
            f"test_{source_stem}.c",
            f"{source_stem}_test.c",
            f"test_{source_stem}.cpp",
            f"{source_stem}_test.cpp",
            f"{source_stem}.test.js",
            f"{source_stem}.test.jsx",
            f"{source_stem}.test.ts",
            f"{source_stem}.test.tsx",
            f"{source_stem}.spec.js",
            f"{source_stem}.spec.jsx",
            f"{source_stem}.spec.ts",
            f"{source_stem}.spec.tsx",
        }:
            score += 8

        for imported_module in imports:
            imported_parts = imported_module.split(".")

            if (
                imported_module == source_module
                or imported_module.endswith("." + source_module)
                or (imported_parts and imported_parts[-1] == source_stem)
            ):
                score += 10
                break

        referenced_functions = 0

        for function_name in candidate_functions:
            if re.search(
                rf"\b{re.escape(function_name)}\b",
                source_excerpt,
            ):
                referenced_functions += 1

            if f"test_{function_name}" in {str(name).lower() for name in test.get("functions", [])}:
                score += 4

        score += min(referenced_functions, 2) * 2

        for class_name in candidate_classes:
            if re.search(
                rf"\b{re.escape(class_name)}\b",
                source_excerpt,
            ):
                score += 3

        matches.append((score, test_path))

    qualified_matches = [match for match in matches if match[0] >= 6]

    if not qualified_matches:
        return None

    qualified_matches.sort(
        key=lambda match: match[0],
        reverse=True,
    )

    best_score, best_path = qualified_matches[0]

    if len(qualified_matches) > 1 and qualified_matches[1][0] == best_score:
        return None

    return best_path
