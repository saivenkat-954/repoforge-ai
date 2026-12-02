# Extend `iter_params_for_processing` with `deduplicate`

Repository: `pallets/click`
Base commit: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
Target file: `src/click/core.py`
Target symbol: `iter_params_for_processing`

## Requirement
Update `iter_params_for_processing` in `src/click/core.py` to accept an optional keyword-only parameter `deduplicate: bool = False`:

```python
def iter_params_for_processing(
    invocation_order: cabc.Sequence[Parameter],
    declaration_order: cabc.Sequence[Parameter],
    *,
    deduplicate: bool = False,
) -> list[Parameter]:
```

- When `deduplicate=False` (default), preserve existing behavior exactly.
- When `deduplicate=True`, return each `Parameter` at most once (by object identity `id(item)`), preserving the sorted processing order (eager parameters first, then invocation order, then declaration order).

## Acceptance Criteria
1. `iter_params_for_processing(invocation_order, declaration_order, deduplicate=True)` removes duplicate `Parameter` references while keeping the first sorted occurrence.
2. Default behavior (`deduplicate=False`) is unchanged and `tests/test_context.py` passes without regressions.
