# RepoForge AI — Benchmark Report

- **Benchmark Run ID:** `bench-6c9e0d69`
- **Timestamp (UTC):** 2026-11-29T13:26:10.021831+00:00
- **RepoForge Version:** 0.1.0
- **Git Commit:** `ab2e7f0`
- **Python Version:** 3.15.2
- **Operating System:** Windows 11
- **Configuration:** {"requested_tasks_per_repo": 4, "repetitions": 3, "include_baseline": true}

## Aggregate Summary

- Repositories evaluated: 6
- Languages covered: C, C++, Go, Java, JavaScript, Python, TypeScript
- Total files scanned: 22
- Total source files analyzed: 15
- Total test files detected: 5
- Total tasks generated / verified / rejected: 15 / 15 / 0
- Overall verification success rate: 100.0%
- Mean verified quality score: 97.33
- Mean semantic diversity score: 55.84
- Unsupported analysis warnings: 1
- Total wall-clock duration (s): 0.106424

## Per-Repository Results

| Fixture | Languages | Generated | Verified | Rejected | Success Rate | Verified Avg Score | Diversity | Median Time (s) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `c_cpp_engine` | C, C++ | 2 | 2 | 0 | 100.0% | 96.40 | 46.67 | 0.0180 |
| `go_api` | Go | 2 | 2 | 0 | 100.0% | 98.20 | 46.67 | 0.0094 |
| `java_backend` | Java | 2 | 2 | 0 | 100.0% | 98.20 | 46.67 | 0.0128 |
| `js_ts_web` | TypeScript, JavaScript | 3 | 3 | 0 | 100.0% | 97.60 | 65.0 | 0.0222 |
| `polyglot_mixed` | JavaScript, TypeScript, Python | 3 | 3 | 0 | 100.0% | 96.40 | 65.0 | 0.0208 |
| `python_service` | Python | 3 | 3 | 0 | 100.0% | 97.18 | 65.0 | 0.0233 |

## Baseline Comparison (File-Only Templates vs. RepoForge)

| Fixture | RepoForge Verified | Baseline Verified | RepoForge Avg Score | Baseline Avg Score |
| :--- | ---: | ---: | ---: | ---: |
| `c_cpp_engine` | 2 | 4 | 96.40 | 94.05 |
| `go_api` | 2 | 4 | 98.20 | 94.05 |
| `java_backend` | 2 | 4 | 98.20 | 94.05 |
| `js_ts_web` | 3 | 4 | 97.60 | 94.05 |
| `polyglot_mixed` | 3 | 4 | 96.40 | 94.05 |
| `python_service` | 3 | 4 | 97.18 | 94.05 |

## Limitations

- Non-Python structural analysis uses heuristic regex and brace matching rather than a full compiler AST.
- Automated quality scores and structural validation do not establish semantic correctness.
- Small local fixture repositories measure deterministic correctness rather than large-scale corpus latency.
