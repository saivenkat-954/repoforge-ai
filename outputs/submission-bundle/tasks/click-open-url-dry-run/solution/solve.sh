#!/bin/bash
set -euo pipefail

python3 - <<'PY'
from pathlib import Path

path = Path("/app/src/click/_termui_impl.py")
text = path.read_text(encoding="utf-8")

old_signature = "def open_url(url: str, wait: bool = False, locate: bool = False) -> int:"
new_signature = """def open_url(
    url: str,
    wait: bool = False,
    locate: bool = False,
    *,
    dry_run: bool = False,
) -> int:"""

assert old_signature in text, "Original open_url signature not found"
text = text.replace(old_signature, new_signature, 1)

open_start = text.index("def open_url(")
body_anchor = "    import subprocess"
body_position = text.find(body_anchor, open_start)

assert body_position != -1, "open_url subprocess import not found"

guard = """    if dry_run:
        if not url.strip():
            raise ValueError("URL must not be empty.")
        return 0

"""

text = text[:body_position] + guard + text[body_position:]

path.write_text(text, encoding="utf-8")
PY
