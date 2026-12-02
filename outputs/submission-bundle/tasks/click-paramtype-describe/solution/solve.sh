#!/bin/bash
set -euo pipefail

python3 - <<'PY'
from pathlib import Path

path = Path("/app/src/click/types.py")
text = path.read_text(encoding="utf-8")

anchor = '''    def shell_complete(
        self, ctx: Context, param: Parameter, incomplete: str
    ) -> list[CompletionItem]:'''

addition = '''    def describe(
        self,
        param: Parameter | None = None,
        ctx: Context | None = None,
    ) -> dict[str, t.Any]:
        """Return a summary dictionary describing this parameter type."""
        metavar = None

        if param is not None:
            if self.is_composite and hasattr(self, "types"):
                metavar = (
                    "<" + " ".join(item.name.upper() for item in self.types) + ">..."
                )
            else:
                metavar = self.get_metavar(param, ctx) if ctx is not None else None

        return {
            "type": "tuple" if self.is_composite else self.name,
            "metavar": metavar,
            "is_composite": bool(self.is_composite),
            "envvar_list_splitter": self.envvar_list_splitter,
        }

'''

assert anchor in text, "Target anchor not found"
assert "def describe(" not in text, "describe() already exists"

text = text.replace(anchor, addition + anchor, 1)
path.write_text(text, encoding="utf-8")
PY
