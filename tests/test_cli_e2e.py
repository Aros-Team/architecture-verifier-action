from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

import architecture_verifier.cli as cli_module
from architecture_verifier.cli import main
from architecture_verifier.git_source import ArchitectureSource
from architecture_verifier.git_source import open_architecture_source as real_open_architecture_source
from tests.helpers import (
    ARCH_EXAMPLE,
    REPORT_SCHEMA,
    TARGET_EXAMPLE,
    copy_architecture,
    mutate_yaml,
    restrict_policies,
    serve_tarball,
    tarball_from_directory,
    write_files,
)


def run_cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def load_report(path: Path) -> dict[str, Any]:
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    schema: Any = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw)
    assert isinstance(raw, dict)
    return raw


def result_by_id(report: dict[str, Any], rule_id: str) -> dict[str, Any]:
    results: list[dict[str, Any]] = report["results"]
    for result in results:
        if result["rule_id"] == rule_id:
            return result
    raise AssertionError(f"Missing result for {rule_id}")


def make_pass_target(tmp_path: Path, name: str = "clean-target") -> Path:
    target = tmp_path / name
    write_files(
        target,
        {
            "src/orders/service.py": "from billing.invoices import build_invoice\n",
            "src/billing/invoices.py": "def build_invoice(ref: str) -> str:\n    return ref\n",
            "src/notifications/sender.py": "def send() -> None:\n    pass\n",
        },
    )
    return target


def make_fail_target(tmp_path: Path, name: str = "fail-target") -> Path:
    target = tmp_path / name
    write_files(
        target,
        {
            "src/orders/service.py": "from notifications.sender import send\n",
            "src/notifications/sender.py": "def send() -> None:\n    pass\n",
        },
    )
    return target


def test_verify_example_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_dir = tmp_path / "report"
    code, out, err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(ARCH_EXAMPLE),
            "--target",
            str(TARGET_EXAMPLE),
            "--scope",
            "all",
            "--fail-on",
            "error",
            "--report-format",
            "both",
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 1
    assert err == ""
    assert (report_dir / "report.json").is_file()
    assert (report_dir / "report.md").is_file()

    report = load_report(report_dir / "report.json")
    assert report["schema_version"] == "1.0"
    assert report["architecture"]["repository"] is None
    assert report["architecture"]["ref"] is None
    assert report["architecture"]["spec_version"] == "1.0.0"
    assert report["target"] == {"path": str(TARGET_EXAMPLE), "scope": "all"}
    assert report["summary"]["overall"] == "fail"
    assert report["summary"]["counts"] == {
        "PASS": 1,
        "FAIL": 2,
        "WARNING": 0,
        "NOT_VERIFIABLE": 2,
        "SKIPPED": 0,
    }
    assert report["summary"]["diagnostics"] == {"error": 0, "warning": 1}

    orders = result_by_id(report, "EXAMPLE-ARCH-001")
    assert orders["status"] == "FAIL"
    assert orders["severity"] == "error"
    assert orders["source"] == "module-dependencies"
    assert orders["resource"] == {"path": "src/orders/service.py", "line": 7}
    violation = orders["evidence"]["violations"][0]
    assert violation["import"] == "notifications.sender"
    assert violation["target_module"] == "notifications"
    assert violation["source_module"] == "orders"
    assert "recommendation" in orders

    layers = result_by_id(report, "EXAMPLE-ARCH-003")
    assert layers["status"] == "FAIL"
    assert layers["source"] == "layers"
    assert layers["resource"] == {"path": "src/catalog/service.py", "line": 7}
    assert layers["evidence"]["violations"][0]["target_layer"] == "application"

    test_annotation = result_by_id(report, "EXAMPLE-ARCH-002")
    assert test_annotation["status"] == "NOT_VERIFIABLE"
    assert test_annotation["source"] == "test-annotation"
    assert "No test annotated" in test_annotation["message"]
    assert test_annotation["evidence"]["reason"] == "no_annotation"

    terraform = result_by_id(report, "EXAMPLE-ARCH-004")
    assert terraform["status"] == "NOT_VERIFIABLE"
    assert terraform["source"] == "terraform"
    assert "missing path 'infrastructure/terraform'" in terraform["message"]
    assert terraform["evidence"]["unverified"][0]["reason"] == "terraform_path_missing"

    adr = result_by_id(report, "EXAMPLE-ARCH-005")
    assert adr["status"] == "PASS"
    assert adr["source"] == "adr"
    assert adr["evidence"]["file"] == "decisions/ADR-0001-example.md"

    diagnostic_codes = [diagnostic["code"] for diagnostic in report["diagnostics"]]
    assert diagnostic_codes == ["PARSE_ERROR"]
    assert report["diagnostics"][0]["severity"] == "warning"
    assert "does not exist" in report["diagnostics"][0]["message"]

    markdown = (report_dir / "report.md").read_text(encoding="utf-8")
    assert "# Architecture Verification Report" in markdown
    assert "**Overall:** `FAIL`" in markdown
    assert "EXAMPLE-ARCH-001" in markdown
    assert "EXAMPLE-ARCH-003" in markdown
    assert "src/orders/service.py:7" in markdown
    assert "PARSE_ERROR" in markdown

    assert "Architecture verification: FAIL" in out
    assert "[FAIL] EXAMPLE-ARCH-001" in out
    assert "Results: 5 total" in out
    assert "Exit code: 1" in out
    assert "Reports:" in out

    # fail-on none never turns rule failures into a gate failure.
    none_dir = tmp_path / "report-none"
    code_none, out_none, _ = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(ARCH_EXAMPLE),
            "--target",
            str(TARGET_EXAMPLE),
            "--fail-on",
            "none",
            "--report-dir",
            str(none_dir),
        ],
    )
    assert code_none == 0
    report_none = load_report(none_dir / "report.json")
    assert report_none["summary"]["overall"] == "fail"
    assert "Exit code: 0" in out_none


def test_verify_clean_target_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arch = copy_architecture(tmp_path)
    restrict_policies(arch, ["EXAMPLE-ARCH-001"])
    target = make_pass_target(tmp_path)
    report_dir = tmp_path / "report"
    code, out, err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 0
    assert err == ""
    report = load_report(report_dir / "report.json")
    assert report["summary"]["overall"] == "pass"
    assert report["summary"]["counts"] == {
        "PASS": 1,
        "FAIL": 0,
        "WARNING": 0,
        "NOT_VERIFIABLE": 0,
        "SKIPPED": 0,
    }
    result = result_by_id(report, "EXAMPLE-ARCH-001")
    assert result["status"] == "PASS"
    assert result["resource"] == {}
    assert result["evidence"]["scanned_files"] == 1
    assert "Architecture verification: PASS" in out
    assert "Exit code: 0" in out


def test_fail_on_warning_and_none_with_warning_severity_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arch = copy_architecture(tmp_path)
    restrict_policies(arch, ["EXAMPLE-ARCH-001"])

    def set_warning(policies: dict[str, Any]) -> None:
        policies["rules"][0]["severity"] = "warning"

    mutate_yaml(arch / "model" / "policies.yaml", set_warning)
    target = make_fail_target(tmp_path)

    def run(fail_on: str, name: str) -> tuple[int, dict[str, Any]]:
        out_dir = tmp_path / name
        code, _out, _err = run_cli(
            capsys,
            [
                "verify",
                "--architecture",
                str(arch),
                "--target",
                str(target),
                "--fail-on",
                fail_on,
                "--report-dir",
                str(out_dir),
            ],
        )
        return code, load_report(out_dir / "report.json")

    code_error, report_error = run("error", "r-error")
    assert code_error == 0
    assert report_error["summary"]["overall"] == "warning"
    assert result_by_id(report_error, "EXAMPLE-ARCH-001")["status"] == "FAIL"
    assert result_by_id(report_error, "EXAMPLE-ARCH-001")["severity"] == "warning"

    code_warning, report_warning = run("warning", "r-warning")
    assert code_warning == 1
    assert report_warning["summary"]["overall"] == "warning"

    code_none, report_none = run("none", "r-none")
    assert code_none == 0
    assert report_none["summary"]["overall"] == "warning"


def test_unsupported_spec_version_exits_2_and_writes_error_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest.__setitem__("spec_version", "2.0.0"))
    report_dir = tmp_path / "report"
    code, out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(TARGET_EXAMPLE),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["summary"]["overall"] == "error"
    assert report["summary"]["diagnostics"] == {"error": 1, "warning": 0}
    assert report["summary"]["counts"]["FAIL"] == 0
    assert report["results"] == []
    assert len(report["diagnostics"]) == 1
    diagnostic = report["diagnostics"][0]
    assert diagnostic["code"] == "UNSUPPORTED_SPEC_VERSION"
    assert diagnostic["severity"] == "error"
    assert diagnostic["resource"] == {"path": "architecture.yaml"}
    assert report["architecture"]["spec_version"] is None
    assert (report_dir / "report.md").is_file()
    assert "UNSUPPORTED_SPEC_VERSION" in out
    assert "Exit code: 2" in out


def test_schema_validation_error_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arch = copy_architecture(tmp_path)

    def break_schema(model: dict[str, Any]) -> None:
        del model["modules"][0]["layer"]

    mutate_yaml(arch / "model" / "modules.yaml", break_schema)
    report_dir = tmp_path / "report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(TARGET_EXAMPLE),
            "--report-format",
            "json",
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["summary"]["overall"] == "error"
    assert any(d["code"] == "SCHEMA_VALIDATION_ERROR" for d in report["diagnostics"])
    # The model failed to load, so no validated spec_version is reported.
    assert report["architecture"]["spec_version"] is None
    assert not (report_dir / "report.md").exists()


def test_missing_architecture_path_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_dir = tmp_path / "report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(tmp_path / "missing-arch"),
            "--target",
            str(TARGET_EXAMPLE),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["diagnostics"][0]["code"] == "NO_ARCHITECTURE_PATH"
    assert report["summary"]["overall"] == "error"
    assert report["architecture"]["spec_version"] is None


def test_missing_target_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_dir = tmp_path / "report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(ARCH_EXAMPLE),
            "--target",
            str(tmp_path / "missing-target"),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["architecture"]["spec_version"] == "1.0.0"
    assert report["diagnostics"][0]["code"] == "CONFIGURATION_ERROR"
    assert "Target path does not exist" in report["diagnostics"][0]["message"]


def test_missing_config_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_dir = tmp_path / "report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(ARCH_EXAMPLE),
            "--target",
            str(TARGET_EXAMPLE),
            "--config",
            str(tmp_path / "missing-config.yaml"),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["diagnostics"][0]["code"] == "CONFIGURATION_ERROR"
    assert "Config file not found" in report["diagnostics"][0]["message"]
    assert report["architecture"]["spec_version"] == "1.0.0"


def test_both_architecture_and_repository_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report_dir = tmp_path / "report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(ARCH_EXAMPLE),
            "--architecture-repository",
            "owner/repo",
            "--target",
            str(TARGET_EXAMPLE),
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    report = load_report(report_dir / "report.json")
    assert report["diagnostics"][0]["code"] == "CONFIGURATION_ERROR"
    assert report["architecture"]["repository"] == "owner/repo"


def test_validate_command_success_and_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli(capsys, ["validate", "--architecture", str(ARCH_EXAMPLE)])
    assert code == 0
    assert err == ""
    assert "Architecture is valid: spec_version 1.0.0" in out
    assert "4 module(s)" in out
    assert "5 policy rule(s)" in out

    arch = copy_architecture(tmp_path)

    def duplicate_rule(policies: dict[str, Any]) -> None:
        policies["rules"].append(dict(policies["rules"][0]))

    mutate_yaml(arch / "model" / "policies.yaml", duplicate_rule)
    code_bad, out_bad, err_bad = run_cli(capsys, ["validate", "--architecture", str(arch)])
    assert code_bad == 2
    assert out_bad == ""
    assert "MODEL_VALIDATION_ERROR" in err_bad
    assert "Duplicate policy id 'EXAMPLE-ARCH-001'" in err_bad

    code_missing, _out_missing, err_missing = run_cli(
        capsys, ["validate", "--architecture", str(tmp_path / "nope")]
    )
    assert code_missing == 2
    assert "NO_ARCHITECTURE_PATH" in err_missing


def test_report_format_selection(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arch = copy_architecture(tmp_path)
    restrict_policies(arch, ["EXAMPLE-ARCH-001"])
    target = make_pass_target(tmp_path)

    json_dir = tmp_path / "json-only"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--report-format",
            "json",
            "--report-dir",
            str(json_dir),
        ],
    )
    assert code == 0
    assert (json_dir / "report.json").is_file()
    assert not (json_dir / "report.md").exists()

    md_dir = tmp_path / "md-only"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--report-format",
            "markdown",
            "--report-dir",
            str(md_dir),
        ],
    )
    assert code == 0
    assert (md_dir / "report.md").is_file()
    assert not (md_dir / "report.json").exists()
    assert "**Overall:** `PASS`" in (md_dir / "report.md").read_text(encoding="utf-8")


def test_missing_test_report_options_produce_error_diagnostic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arch = copy_architecture(tmp_path)
    restrict_policies(arch, ["EXAMPLE-ARCH-001"])
    target = make_pass_target(tmp_path)
    report_dir = tmp_path / "report"
    code, _out, err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--test-report",
            "artifacts/pytest.xml",
            "--test-report",
            "artifacts/jest.json",
            "--test-framework",
            "pytest",
            "--report-dir",
            str(report_dir),
        ],
    )
    assert code == 2
    assert err == ""
    report = load_report(report_dir / "report.json")
    assert report["summary"]["overall"] == "error"
    assert report["summary"]["diagnostics"] == {"error": 2, "warning": 0}
    assert [d["code"] for d in report["diagnostics"]] == ["PARSE_ERROR", "PARSE_ERROR"]
    assert all("not found" in d["message"] for d in report["diagnostics"])


def test_config_scope_filter_applied_in_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arch = copy_architecture(tmp_path)
    restrict_policies(arch, ["EXAMPLE-ARCH-001"])
    target = make_fail_target(tmp_path)
    config = tmp_path / "verifier.yaml"
    config.write_text(
        "scopes:\n  notifications:\n    include: ['src/notifications/**']\n",
        encoding="utf-8",
    )
    scoped_dir = tmp_path / "scoped-report"
    code, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--scope",
            "notifications",
            "--config",
            str(config),
            "--report-dir",
            str(scoped_dir),
        ],
    )
    assert code == 1
    scoped_report = load_report(scoped_dir / "report.json")
    assert scoped_report["target"]["scope"] == "notifications"
    scoped_result = result_by_id(scoped_report, "EXAMPLE-ARCH-001")
    assert scoped_result["status"] == "NOT_VERIFIABLE"
    assert "no source files identified for module 'orders'" in scoped_result["message"]

    all_dir = tmp_path / "all-report"
    code_all, _out, _err = run_cli(
        capsys,
        [
            "verify",
            "--architecture",
            str(arch),
            "--target",
            str(target),
            "--scope",
            "all",
            "--config",
            str(config),
            "--report-dir",
            str(all_dir),
        ],
    )
    assert code_all == 1
    assert result_by_id(load_report(all_dir / "report.json"), "EXAMPLE-ARCH-001")["status"] == "FAIL"


def test_verify_remote_architecture_repository_option(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    report_dir = tmp_path / "report"
    captured: dict[str, Any] = {}
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, seen):

        def fake_open(**kwargs: Any) -> ArchitectureSource:
            captured.update(kwargs)
            kwargs["api_base_url"] = base_url
            return real_open_architecture_source(**kwargs)

        monkeypatch.setattr(cli_module, "open_architecture_source", fake_open)
        code, _out, _err = run_cli(
            capsys,
            [
                "verify",
                "--architecture-repository",
                "owner/repo",
                "--architecture-ref",
                "v1.0.0",
                "--token",
                "cli-token",
                "--target",
                str(TARGET_EXAMPLE),
                "--report-dir",
                str(report_dir),
            ],
        )
    assert code == 1
    report = load_report(report_dir / "report.json")
    assert report["architecture"]["repository"] == "owner/repo"
    assert report["architecture"]["ref"] == "v1.0.0"
    assert report["architecture"]["spec_version"] == "1.0.0"
    assert result_by_id(report, "EXAMPLE-ARCH-001")["status"] == "FAIL"
    assert captured["repository"] == "owner/repo"
    assert captured["ref"] == "v1.0.0"
    assert captured["token"] == "cli-token"
    assert captured["architecture_path"] is None
    assert len(seen) == 1
    assert seen[0]["authorization"] == "Bearer cli-token"
