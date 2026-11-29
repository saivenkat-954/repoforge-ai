import json

from repoforge.pipeline import run_pipeline
from repoforge.task_generation.evidence_detector import detect_category_evidence


def test_javascript_typescript_only_repository_pipeline(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"express": "^4.18.0", "typescript": "^5.0.0"}}),
        encoding="utf-8",
    )
    (src / "routes.ts").write_text(
        """import express from 'express';

export interface RouteConfig {
  prefix: string;
}

// TODO: validate pagination query params
export function registerRoutes(app: any, config: RouteConfig): void {
  app.get('/items', (req: any, res: any) => res.json([]));
}
""",
        encoding="utf-8",
    )
    (src / "routes.test.ts").write_text(
        "import { registerRoutes } from './routes';\ntest('routes', () => {});\n",
        encoding="utf-8",
    )

    report = run_pipeline(tmp_path, count=2)

    assert report["pipeline_status"] == "completed"
    assert "TypeScript" in report["context_summary"]["languages"]
    assert "Express.js" in report["context_summary"]["frameworks"]
    assert report["generation"]["generated_count"] == 2
    assert report["generation"]["verified_count"] == 2
    assert all("src/routes.ts" in task["relevant_files"] for task in report["generation"]["tasks"])


def test_go_only_repository_pipeline(tmp_path):
    (tmp_path / "go.mod").write_text(
        "module example.com/service\n\nrequire github.com/gin-gonic/gin v1.9.1\n",
        encoding="utf-8",
    )
    (tmp_path / "handler.go").write_text(
        """package main

import "github.com/gin-gonic/gin"

type HealthResponse struct {
	Status string
}

// TODO: include uptime in response
func RegisterHealth(r *gin.Engine) {
	r.GET("/health", func(c *gin.Context) {})
}
""",
        encoding="utf-8",
    )
    (tmp_path / "handler_test.go").write_text(
        "package main\nfunc TestHealth() {}\n",
        encoding="utf-8",
    )

    report = run_pipeline(tmp_path, count=2)

    assert report["pipeline_status"] == "completed"
    assert "Go" in report["context_summary"]["languages"]
    assert "Gin" in report["context_summary"]["frameworks"]
    assert report["generation"]["generated_count"] == 2
    assert report["generation"]["verified_count"] == 2


def test_java_and_cpp_mixed_repository_pipeline(tmp_path):
    (tmp_path / "pom.xml").write_text(
        "<project><dependencies><dependency>"
        "<groupId>org.springframework.boot</groupId>"
        "<artifactId>spring-boot-starter-web</artifactId>"
        "</dependency></dependencies></project>",
        encoding="utf-8",
    )
    (tmp_path / "UserController.java").write_text(
        """package com.example.api;

public class UserController {
    @GetMapping("/users")
    public String getUsers(int page) {
        return "[]";
    }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "compute.cpp").write_text(
        """#include <vector>

namespace math {
int sum_values(int a, int b, int c, int d, int e, int f, int g) {
    return a + b + c + d + e + f + g;
}
}
""",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        """def orchestrate(data):
    # TODO: wire cpp compute module
    return data
""",
        encoding="utf-8",
    )

    report = run_pipeline(tmp_path, count=3)

    assert report["pipeline_status"] == "completed"
    languages = set(report["context_summary"]["languages"])
    assert {"Java", "C++", "Python"}.issubset(languages)
    assert report["generation"]["generated_count"] == 3
    assert report["generation"]["verified_count"] == 3


def test_non_python_evidence_does_not_invent_security_or_performance():
    findings = detect_category_evidence(
        {
            "path": "src/service.ts",
            "language": "TypeScript",
            "source_excerpt": (
                "export function process(items: number[]): number {\n"
                "  for (const x of items) {\n"
                "    for (const y of items) {\n"
                "      return x + y;\n"
                "    }\n"
                "  }\n"
                "  return 0;\n"
                "}\n"
            ),
            "function_details": [
                {"name": "process", "line": 1, "end_line": 8, "parameters": ["items"]}
            ],
        }
    )
    categories = {f["category"] for f in findings}
    assert "security" not in categories
    assert "performance" not in categories
