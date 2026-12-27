from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from architecture_verifier import action_entrypoint
from architecture_verifier.action_entrypoint import main, read_input
from tests.helpers import (
    ARCH_EXAMPLE,
    REPO_ROOT,
    serve_tarball,
    tarball_from_directory,
    write_files,
)

DEMO_DIR = REPO_ROOT / "examples" / "consumer-demo"


def read_outputs(path: Path) -> dict[str, str]:
    outputs: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
    return outputs


def set_action_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    workspace: Path,
    output_file: Path,
    summary_file: Path,
    api_base_url: str,
    repository: str = "owner/repo",
    ref: str = "v1.0.0",
    token: str = "action-token",
    report_format: str = "both",
    report_dir: str = "architecture-report",
    test_reports: str = "reports/pytest.xml",
    test_report_alias: str = "",
    test_framework: str = "auto",
    fail_on: str = "error",
) -> None:
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(workspace))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    monkeypatch.setenv("ARCHITECTURE_VERIFIER_API_BASE_URL", api_base_url)
    monkeypatch.setenv("INPUT_ARCHITECTURE_REPOSITORY", repository)
    monkeypatch.setenv("INPUT_ARCHITECTURE_REF", ref)
    monkeypatch.setenv("INPUT_TOKEN", token)
    monkeypatch.setenv("INPUT_SCOPE", "all")
    monkeypatch.setenv("INPUT_TEST_REPORTS", test_reports)
    monkeypatch.setenv("INPUT_TEST_REPORT", test_report_alias)
    monkeypatch.setenv("INPUT_TEST_FRAMEWORK", test_framework)
    monkeypatch.setenv("INPUT_FAIL_ON", fail_on)
    monkeypatch.setenv("INPUT_REPORT_FORMAT", report_format)
    monkeypatch.setenv("INPUT_REPORT_DIR", report_dir)


def test_read_input_accepts_underscore_and_hyphen_forms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INPUT_CONFIG_FILE", raising=False)
    monkeypatch.delenv("INPUT_CONFIG-FILE", raising=False)
    assert read_input("config-file") is None
    monkeypatch.setenv("INPUT_CONFIG-FILE", " hyphen.yaml ")
    assert read_input("config-file") == "hyphen.yaml"
    monkeypatch.setenv("INPUT_CONFIG_FILE", "underscore.yaml")
    assert read_input("config-file") == "underscore.yaml"


def test_action_entrypoint_demo_failure_with_http_tarball(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    shutil.copytree(DEMO_DIR, workspace, ignore=shutil.ignore_patterns("architecture-report"))
    output_file = tmp_path / "github_output.txt"
    summary_file = tmp_path / "github_summary.md"
    output_file.write_text("", encoding="utf-8")
    summary_file.write_text("", encoding="utf-8")
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
        )
        code = main([])
    captured = capsys.readouterr()
    assert code == 1
    assert len(seen) == 1
    assert seen[0]["path"] == "/repos/owner/repo/tarball/v1.0.0"
    assert seen[0]["authorization"] == "Bearer action-token"
    assert seen[0]["accept"] == "application/vnd.github+json"

    outputs = read_outputs(output_file)
    assert outputs == {
        "result": "fail",
        "errors": "1",
        "warnings": "0",
        "report-path": "architecture-report/report.md",
        "report-json": "architecture-report/report.json",
        "report-markdown": "architecture-report/report.md",
    }
    assert (workspace / "architecture-report" / "report.json").is_file()
    assert (workspace / "architecture-report" / "report.md").is_file()
    summary = summary_file.read_text(encoding="utf-8")
    assert "# Architecture Verification Report" in summary
    assert "EXAMPLE-ARCH-001" in summary

    assert "::error file=src/orders/service.py,line=3,title=EXAMPLE-ARCH-001%3A" in captured.out
    assert "::warning" not in captured.out
    assert "EXAMPLE-ARCH-002" in captured.out
    assert "Exit code: 1" in captured.out


def test_action_entrypoint_pass_using_test_report_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    write_files(
        workspace,
        {
            "src/orders/service.py": "from catalog.pricing import price\n",
            "src/catalog/pricing.py": "def price(sku: str) -> int:\n    return 1\n",
            "tests/test_orders.py": (
                "# @architecture-rule EXAMPLE-ARCH-002\n"
                "def test_orders_boundaries():\n"
                "    assert True\n"
            ),
            "reports/pytest.xml": (
                '<testsuite name="pytest"><testcase classname="tests.test_orders" '
                'name="test_orders_boundaries" file="tests/test_orders.py"/></testsuite>'
            ),
            "infrastructure/terraform/main.tf": 'terraform_data "ok" {}\n',
        },
    )
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/main") as (base_url, _seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
            ref="main",
            token="",
            test_reports="",
            test_report_alias="reports/pytest.xml",
        )
        code = main([])
    captured = capsys.readouterr()
    assert code == 0
    outputs = read_outputs(output_file)
    assert outputs["result"] == "pass"
    assert outputs["errors"] == "0"
    assert outputs["warnings"] == "0"
    assert outputs["report-path"] == "architecture-report/report.md"
    assert "::error" not in captured.out
    assert "Architecture verification: PASS" in captured.out


def test_action_entrypoint_error_exit_code_and_json_only_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    write_files(
        workspace,
        {
            "src/orders/service.py": "def run():\n    return 1\n",
            "tests/test_orders.py": (
                "# @architecture-rule EXAMPLE-ARCH-002\ndef test_x():\n    pass\n"
            ),
        },
    )
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, _seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
            test_reports="reports/missing.xml",
            report_format="json",
        )
        code = main([])
    captured = capsys.readouterr()
    assert code == 2
    outputs = read_outputs(output_file)
    assert outputs["result"] == "error"
    assert outputs["errors"] == "1"
    assert outputs["report-path"] == "architecture-report/report.json"
    assert outputs["report-json"] == "architecture-report/report.json"
    assert outputs["report-markdown"] == ""
    assert (workspace / "architecture-report" / "report.json").is_file()
    assert not (workspace / "architecture-report" / "report.md").exists()
    assert summary_file.read_text(encoding="utf-8").startswith("# Architecture Verification Report")
    assert "::error " in captured.out
    assert "PARSE_ERROR" in captured.out


def test_action_entrypoint_config_file_and_scope_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    write_files(
        workspace,
        {
            "verifier.yaml": "scopes:\n  backend:\n    exclude: ['tests/**']\n",
            "src/orders/service.py": "def run() -> int:\n    return 1\n",
            "tests/test_orders.py": "# @architecture-rule EXAMPLE-ARCH-002\ndef test_x():\n    pass\n",
            "infrastructure/terraform/main.tf": 'terraform_data "ok" {}\n',
            "reports/pytest.xml": (
                '<testsuite name="pytest"><testcase classname="tests.test_orders" '
                'name="test_x" file="tests/test_orders.py"/></testsuite>'
            ),
        },
    )
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, _seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
        )
        monkeypatch.setenv("INPUT_CONFIG_FILE", "verifier.yaml")
        monkeypatch.setenv("INPUT_SCOPE", "backend")
        code = main([])
    assert code == 1
    outputs = read_outputs(output_file)
    assert outputs["result"] == "fail"
    report = json.loads((workspace / "architecture-report" / "report.json").read_text(encoding="utf-8"))
    assert report["target"]["scope"] == "backend"
    example_002 = next(r for r in report["results"] if r["rule_id"] == "EXAMPLE-ARCH-002")
    assert example_002["status"] == "NOT_VERIFIABLE"
    assert example_002["evidence"]["reason"] == "no_annotation"


def test_action_entrypoint_uses_github_token_and_invalid_framework(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    write_files(workspace, {"tests/test_orders.py": "# @architecture-rule EXAMPLE-ARCH-002\ndef test_x():\n    pass\n"})
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
            test_framework="bogus",
            token="",
        )
        monkeypatch.setenv("GITHUB_TOKEN", "env-token")
        code = main([])
    assert code == 2
    assert seen[0]["authorization"] == "Bearer env-token"
    outputs = read_outputs(output_file)
    assert outputs["result"] == "error"


def test_action_entrypoint_rejects_invalid_fail_on_and_report_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    set_action_env(
        monkeypatch,
        workspace=workspace,
        output_file=output_file,
        summary_file=summary_file,
        api_base_url="http://127.0.0.1:1",
        fail_on="critical",
        report_format="xml",
    )
    code = main([])
    captured = capsys.readouterr()
    assert code == 2
    outputs = read_outputs(output_file)
    assert outputs["result"] == "error"
    assert outputs["errors"] == "2"
    assert "::error " in captured.out
    report_text = (workspace / "architecture-report" / "report.json").read_text(encoding="utf-8")
    assert "CONFIGURATION_ERROR" in report_text
    assert "Unsupported fail-on value" in report_text
    assert "Unsupported report-format value" in report_text


def test_action_entrypoint_404_architecture_repository_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/other/tarball/v1.0.0") as (base_url, _seen):
        set_action_env(
            monkeypatch,
            workspace=workspace,
            output_file=output_file,
            summary_file=summary_file,
            api_base_url=base_url,
        )
        code = main([])
    capsys.readouterr()
    assert code == 2
    outputs = read_outputs(output_file)
    assert outputs["result"] == "error"
    assert outputs["errors"] == "1"
    report = (workspace / "architecture-report" / "report.json").read_text(encoding="utf-8")
    assert "ARCHITECTURE_SOURCE_ERROR" in report


def test_action_entrypoint_subprocess_integration(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    shutil.copytree(DEMO_DIR, workspace, ignore=shutil.ignore_patterns("architecture-report"))
    output_file = tmp_path / "out.txt"
    output_file.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, seen):
        env: dict[str, Any] = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("INPUT_") and key not in ("GITHUB_API_URL", "GITHUB_TOKEN", "GH_TOKEN")
        }
        env.update(
            {
                "PYTHONPATH": str(REPO_ROOT / "src"),
                "GITHUB_WORKSPACE": str(workspace),
                "GITHUB_OUTPUT": str(output_file),
                "GITHUB_STEP_SUMMARY": str(summary_file),
                "ARCHITECTURE_VERIFIER_API_BASE_URL": base_url,
                "INPUT_ARCHITECTURE_REPOSITORY": "owner/repo",
                "INPUT_ARCHITECTURE_REF": "v1.0.0",
                "INPUT_TOKEN": "subprocess-token",
                "INPUT_TEST_REPORTS": "reports/pytest.xml",
                "INPUT_REPORT_DIR": "architecture-report",
            }
        )
        result = subprocess.run(
            [sys.executable, "-m", "architecture_verifier.action_entrypoint"],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 1, result.stderr
    assert len(seen) == 1
    assert seen[0]["authorization"] == "Bearer subprocess-token"
    outputs = read_outputs(output_file)
    assert outputs["result"] == "fail"
    assert outputs["report-json"] == "architecture-report/report.json"
    assert (workspace / "architecture-report" / "report.json").is_file()
    assert "::error file=src/orders/service.py,line=3" in result.stdout
    assert "Architecture verification: FAIL" in result.stdout
