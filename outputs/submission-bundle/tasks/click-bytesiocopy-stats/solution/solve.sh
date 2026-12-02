#!/bin/bash
set -euo pipefail

python3 - <<'PY'
from pathlib import Path

path = Path("/app/src/click/testing.py")
text = path.read_text(encoding="utf-8")

old = '''    copy_to: io.BytesIO

    def __init__(self, copy_to: io.BytesIO) -> None:
        super().__init__()
        self.copy_to = copy_to

    def flush(self) -> None:
        super().flush()
        self.copy_to.flush()

    def write(self, b: ReadableBuffer) -> int:
        self.copy_to.write(b)
        return super().write(b)'''

new = '''    copy_to: io.BytesIO
    bytes_copied: int

    def __init__(self, copy_to: io.BytesIO) -> None:
        super().__init__()
        self.copy_to = copy_to
        self.bytes_copied = 0

    def flush(self) -> None:
        super().flush()
        self.copy_to.flush()

    def write(self, b: ReadableBuffer) -> int:
        self.copy_to.write(b)
        written = super().write(b)
        self.bytes_copied += written
        return written

    def reset_copied_count(self) -> int:
        previous = self.bytes_copied
        self.bytes_copied = 0
        return previous'''

assert old in text, "Target BytesIOCopy block not found"
text = text.replace(old, new, 1)
path.write_text(text, encoding="utf-8")
PY
