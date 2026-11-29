from repoforge.task_generation.task_generator import (
    _select_related_test_file,
)


def test_matches_test_using_exact_filename():
    candidate = {
        "path": "src/scorer.py",
        "functions": ["score_task"],
        "classes": [],
    }

    tests = [
        {
            "path": "tests/test_scorer.py",
            "functions": [],
            "classes": [],
            "imports": [],
            "source_excerpt": "",
        }
    ]

    result = _select_related_test_file(candidate, tests)

    assert result == "tests/test_scorer.py"


def test_matches_test_using_module_import():
    candidate = {
        "path": "src/repoforge/scorer.py",
        "functions": ["score_task"],
        "classes": [],
    }

    tests = [
        {
            "path": "tests/test_quality.py",
            "functions": ["test_quality"],
            "classes": [],
            "imports": ["repoforge.scorer"],
            "source_excerpt": "",
        }
    ]

    result = _select_related_test_file(candidate, tests)

    assert result == "tests/test_quality.py"


def test_does_not_match_unrelated_test_file():
    candidate = {
        "path": "src/repoforge/scorer.py",
        "functions": ["score_task"],
        "classes": [],
    }

    tests = [
        {
            "path": "tests/test_database.py",
            "functions": ["test_database"],
            "classes": [],
            "imports": ["repoforge.database"],
            "source_excerpt": "def test_database(): pass",
        }
    ]

    result = _select_related_test_file(candidate, tests)

    assert result is None


def test_returns_none_for_ambiguous_matches():
    candidate = {
        "path": "src/repoforge/scorer.py",
        "functions": ["score_task"],
        "classes": [],
    }

    tests = [
        {
            "path": "tests/test_quality.py",
            "functions": [],
            "classes": [],
            "imports": ["repoforge.scorer"],
            "source_excerpt": "",
        },
        {
            "path": "tests/test_scoring.py",
            "functions": [],
            "classes": [],
            "imports": ["repoforge.scorer"],
            "source_excerpt": "",
        },
    ]

    result = _select_related_test_file(candidate, tests)

    assert result is None
