# Add `ParamType.describe()`

Repository: `pallets/click`
Base commit: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
Target file: `src/click/types.py`
Target symbol: `ParamType`

## Requirement
Add a `describe` method to `ParamType` in `src/click/types.py`:

```python
def describe(
    self,
    param: Parameter | None = None,
    ctx: Context | None = None,
) -> dict[str, t.Any]:
```

Return a dictionary with:
- `"type"`: `self.name`
- `"metavar"`: `self.get_metavar(param, ctx=ctx)` when `param is not None`, otherwise `None`
- `"is_composite"`: `bool(self.is_composite)`
- `"envvar_list_splitter"`: `self.envvar_list_splitter`

## Acceptance Criteria
1. Calling `param_type.describe()` returns the expected metadata dictionary with `metavar=None`.
2. Calling `param_type.describe(param=..., ctx=...)` includes the resolved metavar and `is_composite` flag, and `tests/test_info_dict.py` passes.
