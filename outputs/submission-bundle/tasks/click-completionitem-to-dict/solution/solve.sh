#!/bin/bash
set -euo pipefail

python3 - <<'PY'
from pathlib import Path

path = Path("/app/src/click/shell_completion.py")
text = path.read_text(encoding="utf-8")

old = '''    def __getattr__(self, name: str) -> t.Any:
        return self._info.get(name)'''

new = '''    def __getattr__(self, name: str) -> t.Any:
        return self._info.get(name)

    def to_dict(self, include_none_help: bool = False) -> dict[str, t.Any]:
        data: dict[str, t.Any] = {
            "value": self.value,
            "type": self.type,
        }
        if self.help is not None or include_none_help:
            data["help"] = self.help
        for key, val in self._info.items():
            if key not in {"value", "type", "help"}:
                data[key] = val
        return data'''

assert old in text, "Target CompletionItem.__getattr__ not found"
text = text.replace(old, new, 1)
path.write_text(text, encoding="utf-8")
PY
