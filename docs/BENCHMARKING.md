# RepoForge AI — Benchmarking Guide

## Overview

`repoforge.benchmarking` provides an offline, deterministic benchmark suite for measuring RepoForge AI across all seven supported programming languages (`Python`, `JavaScript`, `TypeScript`, `Go`, `Java`, `C`, `C++`).

## Fixture Suite (`benchmarks/fixtures/`)

| Fixture | Languages | Frameworks / Manifests | Notable Signals |
| :--- | :--- | :--- | :--- |
| `python_service` | Python | FastAPI, Pytest (`requirements.txt`) | Route decorator, nested loops, untrusted path, `TODO` |
| `js_ts_web` | JavaScript, TypeScript | Express.js (`package.json`, `tsconfig.json`) | Interfaces, types, classes, arrow functions, Express route, `TODO` |
| `go_api` | Go | Gin (`go.mod`) | Structs, interfaces, receiver methods, Gin route, `TODO` |
| `java_backend` | Java | Spring Boot, JUnit (`pom.xml`) | Interfaces, classes, constructors, `@GetMapping`, `TODO` |
| `c_cpp_engine` | C, C++ | `CMakeLists.txt` | `#include`s, structs, namespaces, classes, wide-parameter function, `TODO` |
| `polyglot_mixed` | Python, TypeScript, JavaScript | Mixed | Malformed `broken.js` (unbalanced braces) + unsupported `NOTES.txt` |

## Running Benchmarks

```powershell
python -m repoforge.cli benchmark --suite all --repetitions 3 --count 4
python -m repoforge.cli benchmark --repo benchmarks/fixtures/python_service --count 4
```

## Metric Definitions

- **Files scanned / Source files analyzed / Test files detected:** Counts from `scan_repository`, `analyze_repository`, and `build_context`.
- **Verification success rate:** `(verified_task_count / generated_task_count) * 100` (or `0.0` when `0` generated).
- **Verified average quality score:** Mean `overall_score` across verified tasks only (`None` when `verified_task_count == 0`).
- **Timing stats:** `min_seconds`, `median_seconds`, and `max_seconds` measured with `time.perf_counter()` across `repetitions`.
- **Tasks per second:** `generated_task_count / total_duration_seconds` (`None` if unavailable).

## Measured Suite Results (`bench-76172521`)

- **Repositories:** 6 (`15` generated, `15` verified, `0` rejected, `100.0%` verification success rate)
- **Languages covered:** C, C++, Go, Java, JavaScript, Python, TypeScript
- **Mean verified quality score:** `97.33`
- **Mean semantic diversity score:** `55.84`
- **Unsupported analysis warnings:** `1` (`polyglot_mixed/broken.js`)
- **Total median duration:** `0.094406s`
