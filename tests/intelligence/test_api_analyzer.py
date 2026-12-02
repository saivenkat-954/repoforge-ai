import os

import pytest

from repoforge.intelligence.api_analyzer import analyze_api_endpoints


def test_analyze_api_endpoints_extracts_python_fastapi_and_flask():
    code_analysis = [
        {
            "path": "src/orders.py",
            "language": "Python",
            "functions": [
                {
                    "name": "list_orders",
                    "line": 5,
                    "decorators": ['app.get("/orders")'],
                },
                {
                    "name": "create_order",
                    "line": 10,
                    "decorators": ['router.post("/orders")'],
                },
            ],
            "classes": [
                {
                    "name": "ItemRoutes",
                    "method_details": [
                        {
                            "name": "handle_items",
                            "line": 20,
                            "decorators": ['app.route("/items", methods=["GET", "POST"])'],
                        }
                    ],
                }
            ],
        }
    ]

    report = analyze_api_endpoints(code_analysis)

    assert report["total_endpoints"] == 4
    endpoints = report["endpoints"]
    assert {
        (ep["method"], ep["path"], ep["handler_symbol"], ep["framework_hint"], ep["analysis_basis"])
        for ep in endpoints
    } == {
        ("GET", "/orders", "list_orders", "FastAPI", "ast_decorator"),
        ("POST", "/orders", "create_order", "FastAPI", "ast_decorator"),
        ("GET", "/items", "handle_items", "Flask", "ast_decorator"),
        ("POST", "/items", "handle_items", "Flask", "ast_decorator"),
    }
    for ep in endpoints:
        assert ep["file_path"] == "src/orders.py"
        assert isinstance(ep["line"], int)


def test_analyze_api_endpoints_extracts_express_go_and_spring(tmp_path):
    (tmp_path / "routes.ts").write_text(
        "function listUsers(req, res) {\n"
        '  app.get("/users", listUsers);\n'
        "}\n"
        'router.post("/sessions", createSession);\n',
        encoding="utf-8",
    )
    (tmp_path / "server.go").write_text(
        "package main\n"
        "func register(r *gin.Engine) {\n"
        '  r.GET("/health", healthCheck)\n'
        '  http.HandleFunc("/metrics", metricsHandler)\n'
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "UserController.java").write_text(
        "public class UserController {\n"
        '  @GetMapping("/api/users")\n'
        '  public String getUsers() { return "ok"; }\n'
        '  @PostMapping("/api/users")\n'
        '  public String createUser() { return "ok"; }\n'
        '  @RequestMapping(value = "/api/status", method = RequestMethod.DELETE)\n'
        '  public String deleteStatus() { return "ok"; }\n'
        "}\n",
        encoding="utf-8",
    )

    code_analysis = [
        {
            "path": "routes.ts",
            "language": "TypeScript",
            "functions": [{"name": "listUsers", "line": 1, "end_line": 3}],
        },
        {
            "path": "server.go",
            "language": "Go",
            "functions": [{"name": "register", "line": 2, "end_line": 5}],
        },
        {
            "path": "UserController.java",
            "language": "Java",
            "functions": [
                {"name": "getUsers", "line": 3, "end_line": 3},
                {"name": "createUser", "line": 5, "end_line": 5},
                {"name": "deleteStatus", "line": 7, "end_line": 7},
            ],
        },
    ]

    report = analyze_api_endpoints(code_analysis, repo_path=tmp_path)
    endpoints = report["endpoints"]

    assert report["total_endpoints"] == 7
    assert {
        (ep["method"], ep["path"], ep["handler_symbol"], ep["framework_hint"], ep["analysis_basis"])
        for ep in endpoints
    } == {
        ("GET", "/users", "listUsers", "Express.js", "heuristic_regex"),
        ("POST", "/sessions", None, "Express.js", "heuristic_regex"),
        ("GET", "/health", "register", "Gin", "heuristic_regex"),
        ("ANY", "/metrics", "register", "net/http", "heuristic_regex"),
        ("GET", "/api/users", "getUsers", "Spring", "heuristic_regex"),
        ("POST", "/api/users", "createUser", "Spring", "heuristic_regex"),
        ("DELETE", "/api/status", "deleteStatus", "Spring", "heuristic_regex"),
    }
    assert any("heuristic regex" in lim.lower() for lim in report["limitations"])


def test_analyze_api_endpoints_deduplicates_and_handles_malformed_inputs():
    invalid_report = analyze_api_endpoints("not-a-list")  # type: ignore[arg-type]
    assert invalid_report["endpoints"] == []
    assert invalid_report["total_endpoints"] == 0
    assert invalid_report["limitations"]

    code_analysis = [
        "bad-record",
        {"path": ""},
        {
            "path": "app.py",
            "functions": [
                "not-a-dict",
                {
                    "name": "ping",
                    "line": 1,
                    "decorators": ['app.get("/ping")', 'app.get("/ping")', 123],
                },
            ],
            "classes": "invalid",
        },
    ]

    report = analyze_api_endpoints(code_analysis)

    assert report["total_endpoints"] == 1
    assert report["endpoints"][0]["path"] == "/ping"
    assert report["endpoints"][0]["method"] == "GET"


def test_analyze_api_endpoints_blocks_symlink_escape_and_does_not_execute_code(tmp_path):
    outside = tmp_path / "outside.js"
    outside.write_text('app.get("/secret", handler);\n', encoding="utf-8")

    marker = tmp_path / "executed.txt"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "evil.py").write_text(
        f'raise RuntimeError("must not execute")\nopen({str(marker)!r}, "w").write("pwned")\n',
        encoding="utf-8",
    )

    escape_link = repo / "escape.js"
    try:
        os.symlink(outside, escape_link)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    code_analysis = [
        {
            "path": "escape.js",
            "language": "JavaScript",
            "functions": [],
        },
        {
            "path": "../outside.js",
            "language": "JavaScript",
            "functions": [],
        },
        {
            "path": "evil.py",
            "language": "Python",
            "functions": [{"name": "ok", "line": 1, "decorators": ['app.get("/safe")']}],
            "classes": [],
        },
    ]

    report = analyze_api_endpoints(code_analysis, repo_path=repo)

    assert not marker.exists()
    assert [ep["path"] for ep in report["endpoints"]] == ["/safe"]
    assert any("unsafe file path" in lim.lower() for lim in report["limitations"])


def test_safe_read_source_rejects_windows_drive_relative_and_junction_paths(tmp_path):
    """FS-09: _safe_read_source rejects Windows drive-relative/UNC/traversal and junctions."""
    import os

    from repoforge.intelligence.api_analyzer import _safe_read_source

    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "routes.py").write_text("def route():\n    return 1\n", encoding="utf-8")

    # Normal relative source path succeeds.
    content, err = _safe_read_source(repo, "src/routes.py")
    assert err is None
    assert content is not None and "def route" in content

    # Drive-relative, absolute, UNC, and traversal paths are rejected.
    for bad_path in (
        r"C:src\routes.py",
        r"C:\src\routes.py",
        r"\\server\share\routes.py",
        "../outside.py",
    ):
        bad_content, bad_err = _safe_read_source(repo, bad_path)
        assert bad_content is None
        assert bad_err is not None and "unsafe file path" in bad_err.lower()

    if os.name == "nt":
        import _winapi

        outside = tmp_path / "outside_api"
        outside.mkdir()
        (outside / "leak.py").write_text("SECRET = 1\n", encoding="utf-8")
        junction = repo / "junc"
        try:
            _winapi.CreateJunction(str(outside), str(junction))
        except OSError:
            return
        try:
            junc_content, junc_err = _safe_read_source(repo, "junc/leak.py")
            assert junc_content is None
            assert junc_err is None
        finally:
            if junction.exists():
                os.rmdir(junction)
