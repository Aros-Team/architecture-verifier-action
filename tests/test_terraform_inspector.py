from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from architecture_verifier.core.engine import VerificationEngine
from architecture_verifier.core.models import (
    DiagnosticCode,
    ExitCode,
    RuleResult,
    Severity,
    Status,
    VerificationReport,
)
from architecture_verifier.model.architecture import ArchitectureModel, Policy, PolicyVerification, TerraformPath
from architecture_verifier.parser import load_architecture
from tests.helpers import ARCH_EXAMPLE, FIXTURES_DIR, write_files

TF_FIXTURES = FIXTURES_DIR / "terraform"


@pytest.fixture(scope="module")
def example_model() -> ArchitectureModel:
    return load_architecture(ARCH_EXAMPLE)


def tf_model(model: ArchitectureModel, *, forbidden: object = None) -> ArchitectureModel:
    params = {"forbidden_resource_types": ["example_forbidden_resource"] if forbidden is None else forbidden}
    policy = Policy(
        id="EXAMPLE-ARCH-004",
        title="Forbidden Terraform resource types",
        severity=Severity.ERROR,
        verification=PolicyVerification(
            strategy="static-analysis",
            inspector="terraform",
            required=True,
            params=params,
        ),
    )
    return replace(model, policies=(policy,))


def result_for(report: VerificationReport, rule_id: str = "EXAMPLE-ARCH-004") -> RuleResult:
    for result in report.results:
        if result.rule_id == rule_id:
            return result
    raise AssertionError("missing result")


def target_with_tf(tmp_path: Path, fixture: str) -> Path:
    target = tmp_path / "consumer"
    content = (TF_FIXTURES / fixture / "main.tf").read_text(encoding="utf-8")
    write_files(target, {"infrastructure/terraform/main.tf": content})
    return target


def test_forbidden_resource_fails_with_parser_line_evidence(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = target_with_tf(tmp_path, "forbidden")
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.source == "terraform"
    assert result.severity == Severity.ERROR
    assert result.resource.path == "infrastructure/terraform/main.tf"
    assert result.resource.line == 6
    violations = result.evidence["violations"]
    assert violations == [
        {
            "resource_type": "example_forbidden_resource",
            "resource_name": "bad",
            "address": "example_forbidden_resource.bad",
            "file": "infrastructure/terraform/main.tf",
            "line": 6,
        }
    ]
    assert result.evidence["scanned_files"] == ["infrastructure/terraform/main.tf"]
    assert result.evidence["resources_scanned"] == 2
    assert result.evidence["forbidden_resource_types"] == ["example_forbidden_resource"]
    assert "example_forbidden_resource" in result.message
    assert result.recommendation is not None
    assert report.diagnostics == []
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_allowed_resources_pass_and_comments_strings_are_not_detected(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = target_with_tf(tmp_path, "allowed")
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.PASS
    assert result.evidence["violations"] == []
    assert result.evidence["scanned_files"] == ["infrastructure/terraform/main.tf"]
    assert result.evidence["resources_scanned"] == 0
    assert report.exit_code == ExitCode.SUCCESS
    assert report.diagnostics == []


def test_malformed_hcl_is_parse_error_and_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = target_with_tf(tmp_path, "malformed")
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["unverified"][0]["reason"] == "parse_error"
    assert result.evidence["unverified"][0]["file"] == "infrastructure/terraform/main.tf"
    diagnostics = [d for d in report.diagnostics if d.code == DiagnosticCode.PARSE_ERROR]
    assert len(diagnostics) == 1
    assert diagnostics[0].severity == Severity.WARNING
    assert diagnostics[0].resource.path == "infrastructure/terraform/main.tf"
    assert "Failed to parse Terraform file" in diagnostics[0].message
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.summary.overall == "fail"


def test_violation_wins_over_malformed_other_file_and_keeps_unverified_reason(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "infrastructure/terraform/main.tf": (
                'resource "example_forbidden_resource" "bad" {}\n'
            ),
            "infrastructure/terraform/broken.tf": 'resource "x" {\n',
        },
    )
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["violations"][0]["file"] == "infrastructure/terraform/main.tf"
    assert result.evidence["unverified"][0]["file"] == "infrastructure/terraform/broken.tf"
    assert any(d.code == DiagnosticCode.PARSE_ERROR for d in report.diagnostics)


def test_missing_declared_terraform_path_is_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    target.mkdir()
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    reason = result.evidence["unverified"][0]
    assert reason["reason"] == "terraform_path_missing"
    assert reason["path"] == "infrastructure/terraform"
    diagnostics = [d for d in report.diagnostics if d.code == DiagnosticCode.PARSE_ERROR]
    assert len(diagnostics) == 1
    assert diagnostics[0].severity == Severity.WARNING
    assert "does not exist" in diagnostics[0].message
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_fallback_to_whole_target_when_no_terraform_paths_declared(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    model = tf_model(example_model)
    model = replace(model, deployment=replace(model.deployment, terraform=()))
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "infra/network/main.tf": 'resource "example_forbidden_resource" "x" {}\n',
            "infra/storage/main.tf": 'resource "terraform_data" "y" {}\n',
        },
    )
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["scanned_files"] == ["infra/network/main.tf", "infra/storage/main.tf"]
    assert result.evidence["violations"][0]["file"] == "infra/network/main.tf"
    assert result.evidence["violations"][0]["line"] == 1

    empty = tmp_path / "empty"
    empty.mkdir()
    empty_report = VerificationEngine(model).verify(empty)
    empty_result = result_for(empty_report)
    assert empty_result.status == Status.PASS
    assert empty_result.evidence["scanned_files"] == []
    assert empty_result.evidence["resources_scanned"] == 0


def test_tf_json_supported_and_malformed_tf_json_diagnosed(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    document = {"resource": {"example_forbidden_resource": {"bad_json": {"name": "x"}}}}
    write_files(target, {"infrastructure/terraform/main.tf.json": json.dumps(document)})
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["violations"][0]["resource_type"] == "example_forbidden_resource"
    assert result.evidence["violations"][0]["file"] == "infrastructure/terraform/main.tf.json"
    assert result.evidence["violations"][0]["line"] == 1

    bad = tmp_path / "bad-consumer"
    write_files(bad, {"infrastructure/terraform/main.tf.json": "{ not json"})
    bad_report = VerificationEngine(tf_model(example_model)).verify(bad)
    bad_result = result_for(bad_report)
    assert bad_result.status == Status.NOT_VERIFIABLE
    assert any(d.code == DiagnosticCode.PARSE_ERROR for d in bad_report.diagnostics)


def test_declared_path_can_be_a_single_tf_file(example_model: ArchitectureModel, tmp_path: Path) -> None:
    model = tf_model(example_model)
    model = replace(
        model,
        deployment=replace(
            model.deployment,
            terraform=(TerraformPath(path="deploy/main.tf"),),
        ),
    )
    target = tmp_path / "consumer"
    write_files(target, {"deploy/main.tf": 'resource "example_forbidden_resource" "x" {}\n'})
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.resource.path == "deploy/main.tf"


@pytest.mark.parametrize("bad_path", ["../outside-terraform", "/etc/terraform", "~/terraform"])
def test_unsafe_declared_paths_are_rejected(
    example_model: ArchitectureModel, tmp_path: Path, bad_path: str
) -> None:
    model = tf_model(example_model)
    model = replace(
        model,
        deployment=replace(model.deployment, terraform=(TerraformPath(path=bad_path),)),
    )
    target = tmp_path / "consumer"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["unverified"][0]["reason"] == "unsafe_path"
    assert any(
        d.code == DiagnosticCode.PARSE_ERROR and "escapes" in d.message or "relative" in d.message
        for d in report.diagnostics
    )


def test_excluded_terraform_files_are_not_scanned(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "infrastructure/terraform/main.tf": 'resource "terraform_data" "ok" {}\n',
            "infrastructure/terraform/build/bad.tf": 'resource "example_forbidden_resource" "x" {}\n',
        },
    )
    report = VerificationEngine(tf_model(example_model)).verify(target)
    result = result_for(report)
    assert result.status == Status.PASS
    assert result.evidence["scanned_files"] == ["infrastructure/terraform/main.tf"]
    assert report.diagnostics == []


def test_invalid_terraform_params_are_model_validation_error(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = target_with_tf(tmp_path, "allowed")
    param_cases: tuple[dict[str, Any], ...] = (
        {},
        {"forbidden_resource_types": []},
        {"forbidden_resource_types": [1]},
    )
    for params in param_cases:
        model = replace(
            tf_model(example_model),
            policies=(
                Policy(
                    id="EXAMPLE-ARCH-004",
                    title="bad params",
                    severity=Severity.ERROR,
                    verification=PolicyVerification(
                        strategy="static-analysis",
                        inspector="terraform",
                        params=params,
                    ),
                ),
            ),
        )
        report = VerificationEngine(model).verify(target)
        result = result_for(report)
        assert result.status == Status.NOT_VERIFIABLE
        assert any(d.code == DiagnosticCode.MODEL_VALIDATION_ERROR for d in report.diagnostics)
        assert report.exit_code == ExitCode.CONFIGURATION_ERROR
