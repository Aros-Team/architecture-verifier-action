from __future__ import annotations

import json
import re
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from architecture_verifier import __version__
from architecture_verifier.cli import main
from tests.helpers import REPORT_SCHEMA, REPO_ROOT

DEMO_DIR = REPO_ROOT / "examples" / "consumer-demo"


def load_demo_report(report_dir: Path) -> dict[str, Any]:
    raw: Any = json.loads((report_dir / "report.json").read_text(encoding="utf-8"))
    schema: Any = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw)
    assert isinstance(raw, dict)
    return raw


def results_by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {result["rule_id"]: result for result in report["results"]}


def test_consumer_demo_cli_end_to_end_with_glob_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    report_dir = tmp_path / "demo-report"
    monkeypatch.chdir(DEMO_DIR)
    code = main(
        [
            "verify",
            "--architecture",
            "architecture",
            "--target",
            ".",
            "--test-report",
            "reports/*.xml",
            "--test-framework",
            "auto",
            "--fail-on",
            "error",
            "--report-format",
            "both",
            "--report-dir",
            str(report_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == ""
    assert "Architecture verification: FAIL" in captured.out
    report = load_demo_report(report_dir)
    assert report["summary"] == {
        "overall": "fail",
        "counts": {"PASS": 4, "FAIL": 1, "WARNING": 0, "NOT_VERIFIABLE": 0, "SKIPPED": 0},
        "diagnostics": {"error": 0, "warning": 0},
    }
    assert report["diagnostics"] == []
    by_id = results_by_id(report)
    assert by_id["EXAMPLE-ARCH-001"]["status"] == "FAIL"
    assert by_id["EXAMPLE-ARCH-001"]["resource"] == {"path": "src/orders/service.py", "line": 3}
    assert by_id["EXAMPLE-ARCH-002"]["status"] == "PASS"
    assert by_id["EXAMPLE-ARCH-002"]["evidence"]["execution_status"] == "passed"
    assert by_id["EXAMPLE-ARCH-002"]["evidence"]["framework"] == "pytest"
    assert by_id["EXAMPLE-ARCH-002"]["evidence"]["file"] == "tests/test_orders_boundaries.py"
    assert by_id["EXAMPLE-ARCH-002"]["evidence"]["test"] == "test_orders_boundaries_are_enforced"
    assert by_id["EXAMPLE-ARCH-002"]["evidence"]["match"]["method"] == "python:file+name"
    assert by_id["EXAMPLE-ARCH-003"]["status"] == "PASS"
    assert by_id["EXAMPLE-ARCH-004"]["status"] == "PASS"
    assert by_id["EXAMPLE-ARCH-005"]["status"] == "PASS"
    markdown = (report_dir / "report.md").read_text(encoding="utf-8")
    assert "EXAMPLE-ARCH-001" in markdown
    assert "EXAMPLE-ARCH-002" in markdown
    assert "### FAIL — EXAMPLE-ARCH-001" in markdown


def test_consumer_demo_passes_after_removing_violation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    consumer = tmp_path / "demo"
    shutil.copytree(DEMO_DIR, consumer)
    write_fixed = consumer / "src" / "orders" / "service.py"
    write_fixed.write_text(
        "from catalog.service import list_price\n\n\ndef place_order(sku: str) -> int:\n    return list_price(sku)\n",
        encoding="utf-8",
    )
    report_dir = tmp_path / "report"
    code = main(
        [
            "verify",
            "--architecture",
            str(consumer / "architecture"),
            "--target",
            str(consumer),
            "--test-report",
            str(consumer / "reports" / "pytest.xml"),
            "--report-dir",
            str(report_dir),
        ]
    )
    capsys.readouterr()
    assert code == 0
    report = load_demo_report(report_dir)
    assert report["summary"]["overall"] == "pass"
    assert report["summary"]["counts"] == {
        "PASS": 5,
        "FAIL": 0,
        "WARNING": 0,
        "NOT_VERIFIABLE": 0,
        "SKIPPED": 0,
    }


def test_action_yml_matches_contract_interface() -> None:
    action: Any = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
    assert isinstance(action, dict)
    assert action["runs"]["using"] == "docker"
    assert action["runs"]["image"] == "Dockerfile"
    assert isinstance(action["branding"]["icon"], str) and isinstance(action["branding"]["color"], str)
    assert len(action["description"]) <= 125
    inputs = action["inputs"]
    assert inputs["architecture-repository"]["required"] is True
    expected_defaults = {
        "architecture-ref": "main",
        "scope": "all",
        "test-framework": "auto",
        "fail-on": "error",
        "report-format": "both",
        "report-dir": "architecture-report",
    }
    for key, default in expected_defaults.items():
        assert inputs[key]["default"] == default
    for key in ("token", "config-file", "test-reports", "test-report"):
        assert key in inputs
    outputs = action["outputs"]
    assert set(outputs) == {"result", "errors", "warnings", "report-path", "report-json", "report-markdown"}
    for entry in outputs.values():
        assert isinstance(entry["description"], str) and entry["description"]

    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert 'ENTRYPOINT ["architecture-verifier-action"]' in dockerfile
    assert "USER 1001:1001" in dockerfile


def test_release_please_and_ci_files_are_consistent() -> None:
    version = (REPO_ROOT / "version.txt").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert version == __version__
    manifest: Any = json.loads((REPO_ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    assert manifest == {".": version}
    config: Any = json.loads((REPO_ROOT / "release-please-config.json").read_text(encoding="utf-8"))
    assert config["release-type"] == "simple"
    assert config["bump-minor-pre-major"] is True
    assert config["packages"]["."]["package-name"] == "architecture-verifier-action"
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        pyproject: Any = tomllib.load(handle)
    assert pyproject["project"]["version"] == version
    assert "architecture-verifier-action" in pyproject["project"]["scripts"]

    release_workflow: Any = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "release-please.yml").read_text(encoding="utf-8")
    )
    assert release_workflow["permissions"] == {"contents": "write", "pull-requests": "write"}
    steps = release_workflow["jobs"]["release-please"]["steps"]
    assert steps[0]["uses"].startswith("googleapis/release-please-action@v4")

    ci_workflow: Any = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    assert ci_workflow["permissions"] == {"contents": "read"}
    assert set(ci_workflow["jobs"]) == {"test", "docker-build"}
    test_steps = ci_workflow["jobs"]["test"]["steps"]
    commands = "\n".join(str(step.get("run", "")) for step in test_steps)
    assert "pytest" in commands
    assert "mypy" in commands
