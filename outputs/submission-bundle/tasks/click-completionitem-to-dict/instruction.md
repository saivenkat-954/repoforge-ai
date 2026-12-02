# Add `CompletionItem.to_dict()`

Repository: `pallets/click`
Base commit: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
Target file: `src/click/shell_completion.py`
Target symbol: `CompletionItem`

## Requirement
Add a `to_dict` method to `CompletionItem` in `src/click/shell_completion.py`:

```python
def to_dict(self, include_none_help: bool = False) -> dict[str, t.Any]:
```

- Start with `{"value": self.value, "type": self.type}`.
- Include `"help": self.help` when `self.help is not None or include_none_help`.
- Include extra metadata keys from `self._info` without overwriting `"value"`, `"type"`, or `"help"`.

## Acceptance Criteria
1. `CompletionItem("run", type="plain", help="Run task", group="cmds").to_dict()` returns `{"value": "run", "type": "plain", "help": "Run task", "group": "cmds"}`.
2. `include_none_help=False` omits `"help"` when `help is None`, `include_none_help=True` includes `"help": None`, and `tests/test_shell_completion.py` passes.
