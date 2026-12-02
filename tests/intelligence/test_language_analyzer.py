from repoforge.intelligence.ast_analyzer import MAX_FILE_SIZE
from repoforge.intelligence.language_analyzer import (
    analyze_multilanguage_repository,
    analyze_source_file,
)


def test_extracts_javascript_symbols_and_locations(tmp_path):
    js_file = tmp_path / "app.js"
    js_file.write_text(
        """import express from 'express';
const helper = require('./helper');

export function startServer(port) {
  return port;
}

export const buildRouter = async (prefix, options) => {
  return prefix;
};

class UserController {
  getUser(id) {
    return id;
  }
}
""",
        encoding="utf-8",
    )

    result = analyze_source_file(js_file, "JavaScript")

    assert result["language"] == "JavaScript"
    assert result["analysis_mode"] == "heuristic_structural"
    assert result["errors"] == []
    assert result["limitations"]
    assert "express" in result["imports"]
    assert "./helper" in result["imports"]
    assert "startServer" in result["exports"]
    assert "buildRouter" in result["exports"]

    func_names = {f["name"]: f for f in result["functions"]}
    assert "startServer" in func_names
    assert func_names["startServer"]["line"] == 4
    assert func_names["startServer"]["parameters"] == ["port"]
    assert "buildRouter" in func_names
    assert func_names["buildRouter"]["async"] is True
    assert func_names["buildRouter"]["parameters"] == ["prefix", "options"]

    assert len(result["classes"]) == 1
    assert result["classes"][0]["name"] == "UserController"
    assert "getUser" in result["classes"][0]["methods"]


def test_extracts_typescript_interfaces_types_and_functions(tmp_path):
    ts_file = tmp_path / "service.ts"
    ts_file.write_text(
        """import { Request } from 'express';

export interface UserProfile {
  id: string;
  email: string;
}

export type UserId = string;

export function formatUser(profile: UserProfile): string {
  return profile.email;
}

export class AuthService {
  login(user: string, pass: string): boolean {
    return true;
  }
}
""",
        encoding="utf-8",
    )

    result = analyze_source_file(ts_file, "TypeScript")

    assert result["language"] == "TypeScript"
    assert "express" in result["imports"]
    assert [i["name"] for i in result["interfaces"]] == ["UserProfile"]
    assert result["interfaces"][0]["line"] == 3
    assert [t["name"] for t in result["type_aliases"]] == ["UserId"]
    assert [f["name"] for f in result["functions"]] == ["formatUser"]
    assert result["functions"][0]["parameters"] == ["profile"]
    assert result["classes"][0]["name"] == "AuthService"
    assert result["classes"][0]["methods"] == ["login"]


def test_extracts_go_package_structs_interfaces_and_methods(tmp_path):
    go_file = tmp_path / "server.go"
    go_file.write_text(
        """package server

import (
	"fmt"
	"net/http"
)

type Store interface {
	Get(id string) string
}

type Handler struct {
	store Store
}

func NewHandler(s Store) *Handler {
	return &Handler{store: s}
}

func (h *Handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	fmt.Fprintln(w, "ok")
}
""",
        encoding="utf-8",
    )

    result = analyze_source_file(go_file, "Go")

    assert result["package"] == "server"
    assert "fmt" in result["imports"]
    assert "net/http" in result["imports"]
    assert [i["name"] for i in result["interfaces"]] == ["Store"]
    assert [s["name"] for s in result["structs"]] == ["Handler"]
    func_names = [f["name"] for f in result["functions"]]
    assert "NewHandler" in func_names
    assert "ServeHTTP" in func_names


def test_extracts_java_classes_interfaces_methods_and_constructors(tmp_path):
    java_file = tmp_path / "UserService.java"
    java_file.write_text(
        """package com.example.users;

import java.util.List;

public interface UserRepository {
    List<String> findAll();
}

public class UserService {
    private final UserRepository repo;

    public UserService(UserRepository repo) {
        this.repo = repo;
    }

    public List<String> listUsers(int limit) {
        return repo.findAll();
    }
}
""",
        encoding="utf-8",
    )

    result = analyze_source_file(java_file, "Java")

    assert result["package"] == "com.example.users"
    assert "java.util.List" in result["imports"]
    assert [i["name"] for i in result["interfaces"]] == ["UserRepository"]
    assert len(result["classes"]) == 1
    assert result["classes"][0]["name"] == "UserService"
    assert "UserService" in result["classes"][0]["methods"]
    assert "listUsers" in result["classes"][0]["methods"]


def test_extracts_c_and_cpp_structures(tmp_path):
    c_file = tmp_path / "math_utils.c"
    c_file.write_text(
        """#include <stdio.h>
#include "math_utils.h"

struct Point {
    int x;
    int y;
};

int add_points(int a, int b) {
    return a + b;
}
""",
        encoding="utf-8",
    )

    cpp_file = tmp_path / "engine.cpp"
    cpp_file.write_text(
        """#include <vector>

namespace core {
class Engine {
public:
    void start() {}
};

struct Config {
    int workers;
};

int run_engine(int workers) {
    return workers;
}
}
""",
        encoding="utf-8",
    )

    c_res = analyze_source_file(c_file, "C")
    assert "stdio.h" in c_res["imports"]
    assert "math_utils.h" in c_res["imports"]
    assert [s["name"] for s in c_res["structs"]] == ["Point"]
    assert [f["name"] for f in c_res["functions"]] == ["add_points"]

    cpp_res = analyze_source_file(cpp_file, "C++")
    assert "vector" in cpp_res["imports"]
    assert "core" in cpp_res["namespaces"]
    assert [c["name"] for c in cpp_res["classes"]] == ["Engine"]
    assert [s["name"] for s in cpp_res["structs"]] == ["Config"]
    assert any(f["name"] == "run_engine" for f in cpp_res["functions"])


def test_handles_malformed_and_oversized_files_explicitly(tmp_path):
    bad_js = tmp_path / "broken.js"
    bad_js.write_text("function broken(a) {\n  return a;\n", encoding="utf-8")

    bad_res = analyze_source_file(bad_js, "JavaScript")
    assert any("Unbalanced braces" in err for err in bad_res["errors"])

    big_go = tmp_path / "huge.go"
    big_go.write_text("package main\n// " + ("x" * (MAX_FILE_SIZE + 50)), encoding="utf-8")

    big_res = analyze_source_file(big_go, "Go")
    assert "File exceeds analysis size limit" in big_res["errors"]


def test_multilanguage_repository_ignores_build_and_vendor_dirs(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "index.ts").write_text(
        "export function ok(): number { return 1; }\n", encoding="utf-8"
    )
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text(
        "function ignored() {}\n", encoding="utf-8"
    )

    report = analyze_multilanguage_repository(str(tmp_path))
    assert report["total_files"] == 1
    assert report["files"][0]["path"] == "src/index.ts"


def test_go_raw_string_backtick_with_backslash_preserves_braces_and_functions(tmp_path):
    go_file = tmp_path / "paths.go"
    go_file.write_text(
        """package main

func firstPath() string {
    return `C:\\path\\`
}

func secondFunc(x int) int {
    return x + 1
}
""",
        encoding="utf-8",
    )

    result = analyze_source_file(go_file, "Go")

    assert result["errors"] == []
    assert [f["name"] for f in result["functions"]] == ["firstPath", "secondFunc"]


def test_accurate_1_based_method_line_numbers_in_js_ts_and_java(tmp_path):
    ts_file = tmp_path / "service.ts"
    ts_file.write_text(
        """export class OrderService {
  private count = 0;

  async getOrder(id: string): Promise<string> {
    return id;
  }

  reset() {
    this.count = 0;
  }
}
""",
        encoding="utf-8",
    )

    ts_res = analyze_source_file(ts_file, "TypeScript")
    ts_methods = {m["name"]: m for m in ts_res["classes"][0]["method_details"]}
    assert ts_methods["getOrder"]["line"] == 4
    assert ts_methods["getOrder"]["async"] is True
    assert ts_methods["reset"]["line"] == 8

    java_file = tmp_path / "OrderService.java"
    java_file.write_text(
        """public class OrderService {
    private int count = 0;

    public OrderService() {
        this.count = 1;
    }

    public int getCount() {
        return count;
    }
}
""",
        encoding="utf-8",
    )

    java_res = analyze_source_file(java_file, "Java")
    java_methods = {m["name"]: m for m in java_res["classes"][0]["method_details"]}
    assert java_methods["OrderService"]["line"] == 4
    assert java_methods["getCount"]["line"] == 8


def test_non_utf8_source_file_handled_without_unicode_decode_error(tmp_path):
    js_file = tmp_path / "legacy.js"
    js_file.write_bytes(b"// comment \xff\xfe\nfunction greet(name) {\n  return name;\n}\n")

    result = analyze_source_file(js_file, "JavaScript")

    assert result["errors"] == []
    assert [f["name"] for f in result["functions"]] == ["greet"]


def test_adversarial_long_lines_complete_quickly_without_redos(tmp_path):
    import time

    long_tokens = ("ident " * 9000).strip()

    js_file = tmp_path / "long.ts"
    js_file.write_text(
        f"const a = {long_tokens};\nexport function ok() {{ return 1; }}\n",
        encoding="utf-8",
    )
    java_file = tmp_path / "Long.java"
    java_file.write_text(
        f"class Long {{\nString s = {long_tokens};\npublic int ok() {{ return 1; }}\n}}\n",
        encoding="utf-8",
    )
    cpp_file = tmp_path / "long.cpp"
    cpp_file.write_text(
        f"// header\n{long_tokens}\nint ok() {{ return 1; }}\n",
        encoding="utf-8",
    )

    start = time.monotonic()
    js_res = analyze_source_file(js_file, "TypeScript")
    java_res = analyze_source_file(java_file, "Java")
    cpp_res = analyze_source_file(cpp_file, "C++")
    elapsed = time.monotonic() - start

    assert elapsed < 1.0
    assert [f["name"] for f in js_res["functions"]] == ["ok"]
    assert [f["name"] for f in java_res["functions"]] == ["ok"]
    assert [f["name"] for f in cpp_res["functions"]] == ["ok"]
