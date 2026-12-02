# Add `dry_run` mode to `open_url`

Repository: `pallets/click`
Base commit: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
Target file: `src/click/_termui_impl.py`
Target symbol: `open_url`

## Requirement
Update `open_url` in `src/click/_termui_impl.py` to accept an optional keyword-only parameter `dry_run: bool = False`:

```python
def open_url(
    url: str,
    wait: bool = False,
    locate: bool = False,
    *,
    dry_run: bool = False,
) -> int:
```

- When `dry_run=True`, validate that `url.strip()` is non-empty (raising `ValueError("URL must not be empty.")` if empty or whitespace-only) and return `0` without launching any subprocess, `os.startfile`, or `webbrowser.open`.
- When `dry_run=False` (default), preserve existing behavior.

## Acceptance Criteria
1. `open_url("https://example.com", dry_run=True)` returns `0` without spawning any external process or browser.
2. `open_url("   ", dry_run=True)` raises `ValueError` and `tests/test_termui.py` passes.
