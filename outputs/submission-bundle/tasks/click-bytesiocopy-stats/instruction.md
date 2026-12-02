# Track `bytes_copied` on `BytesIOCopy`

Repository: `pallets/click`
Base commit: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
Target file: `src/click/testing.py`
Target symbol: `BytesIOCopy`

## Requirement
Extend `BytesIOCopy` in `src/click/testing.py`:
- Initialize `self.bytes_copied: int = 0` in `__init__`.
- Increment `self.bytes_copied` by the number of bytes written (the return value of `super().write(b)`) in `write()`.
- Add `reset_copied_count(self) -> int` which resets `self.bytes_copied` to `0` and returns the previous count.

## Acceptance Criteria
1. `BytesIOCopy.bytes_copied` accurately accumulates bytes written across multiple `write()` calls.
2. `reset_copied_count()` returns the previous count and resets `bytes_copied` to `0`, and `tests/test_testing.py` passes.
