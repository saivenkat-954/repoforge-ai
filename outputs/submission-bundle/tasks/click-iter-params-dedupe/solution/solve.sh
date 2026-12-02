#!/bin/bash
set -euo pipefail

python3 - <<'PY'
from pathlib import Path

path = Path("/app/src/click/core.py")
text = path.read_text(encoding="utf-8")

old = '''def iter_params_for_processing(
    invocation_order: cabc.Sequence[Parameter],
    declaration_order: cabc.Sequence[Parameter],
) -> list[Parameter]:'''

new = '''def iter_params_for_processing(
    invocation_order: cabc.Sequence[Parameter],
    declaration_order: cabc.Sequence[Parameter],
    *,
    deduplicate: bool = False,
) -> list[Parameter]:'''

assert old in text, "Target signature not found"
text = text.replace(old, new, 1)

old_ret = "    return sorted(declaration_order, key=sort_key)"
new_ret = '''    ordered = sorted(declaration_order, key=sort_key)
    if not deduplicate:
        return ordered

    seen: set[int] = set()
    unique: list[Parameter] = []
    for item in ordered:
        marker = id(item)
        if marker not in seen:
            seen.add(marker)
            unique.append(item)
    return unique'''

assert old_ret in text, "Target return statement not found"
text = text.replace(old_ret, new_ret, 1)
path.write_text(text, encoding="utf-8")
PY
