from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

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
from architecture_verifier.parser import load_architecture
from tests.helpers import ARCH_EXAMPLE, copy_architecture, mutate_yaml


def restrict_to_adr(arch: Path) -> None:
    def mutate(policies: dict) -> None:
        policies["rules"] = [rule for rule in policies["rules"] if rule["id"] == "EXAMPLE-ARCH-005"]

    mutate_yaml(arch / "model" / "policies.yaml", mutate)


def result_for(report: VerificationReport) -> RuleResult:
    assert len(report.results) == 1
    return report.results[0]


def adr_path(arch: Path) -> Path:
    return arch / "decisions" / "ADR-0001-example.md"


def test_example_adr_passes_with_status_and_default_sections(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.PASS
    assert result.source == "adr"
    assert result.evidence["decision"] == "ADR-0001"
    assert result.evidence["file"] == "decisions/ADR-0001-example.md"
    assert result.evidence["status"] == "Aceptado"
    assert result.evidence["required_status"] == "Aceptado"
    assert result.evidence["missing_sections"] == []
    assert result.evidence["violations"] == []
    assert "Estado" in result.evidence["required_sections"]
    assert report.diagnostics == []
    assert report.exit_code == ExitCode.SUCCESS


def test_wrong_status_fails_with_evidence(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    text = adr_path(arch).read_text(encoding="utf-8").replace(
        "- **Estado:** Aceptado", "- **Estado:** Propuesto"
    )
    adr_path(arch).write_text(text, encoding="utf-8")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.severity == Severity.WARNING
    assert result.resource.path == "decisions/ADR-0001-example.md"
    assert result.evidence["status"] == "Propuesto"
    assert result.evidence["violations"] == [
        {"reason": "required_status_mismatch", "expected": "Aceptado", "actual": "Propuesto"}
    ]
    assert report.exit_code == ExitCode.SUCCESS
    assert report.summary.overall == "warning"


def test_missing_required_section_fails_and_ignores_fenced_headings(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    text = adr_path(arch).read_text(encoding="utf-8").replace("## Consecuencias", "Consecuencias")
    text = text.replace("## Problema", "```markdown\n## Problema\n```")
    adr_path(arch).write_text(text, encoding="utf-8")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["missing_sections"] == ["Problema", "Consecuencias"]
    assert "Problema" in result.message and "Consecuencias" in result.message
    assert result.recommendation is not None


def test_missing_adr_fails_with_searched_files(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    adr_path(arch).unlink()
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["reason"] == "adr_not_found"
    assert result.evidence["searched_directory"] == "decisions"
    assert result.evidence["files_searched"] == ["decisions/ADR-template.md"]
    assert report.diagnostics == []


def test_missing_decisions_directory_fails(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    shutil.rmtree(arch / "decisions")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["reason"] == "decisions_directory_missing"


def test_malformed_adr_heading_is_parse_error_and_not_verifiable(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    adr_path(arch).write_text("# Some other heading\n\n- **Estado:** Aceptado\n", encoding="utf-8")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert any(d.code == DiagnosticCode.PARSE_ERROR for d in report.diagnostics)
    assert any("valid heading" in d.message for d in report.diagnostics)
    # EXAMPLE-ARCH-005 has severity warning, so the required NOT_VERIFIABLE
    # result surfaces as a warning overall and does not fail the error gate.
    assert report.exit_code == ExitCode.SUCCESS
    assert report.summary.overall == "warning"


def test_unreadable_adr_file_is_parse_error_and_not_verifiable(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    adr_path(arch).write_bytes(b"\xff\xfe\x00not utf8")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert any(d.code == DiagnosticCode.PARSE_ERROR for d in report.diagnostics)


def test_duplicate_adr_headings_are_ambiguous_and_not_verifiable(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    text = adr_path(arch).read_text(encoding="utf-8")
    (arch / "decisions" / "ADR-0001-copy.md").write_text(text, encoding="utf-8")
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert sorted(result.evidence["ambiguous_files"]) == [
        "decisions/ADR-0001-copy.md",
        "decisions/ADR-0001-example.md",
    ]
    ambiguous_diags = [d for d in report.diagnostics if d.code == DiagnosticCode.PARSE_ERROR]
    assert len(ambiguous_diags) == 1
    assert "Multiple ADR files" in ambiguous_diags[0].message


def test_metadata_variant_case_and_spacing_and_custom_sections(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    text = adr_path(arch).read_text(encoding="utf-8").replace(
        "- **Estado:** Aceptado", "- **estado**:   aceptado"
    )
    adr_path(arch).write_text(text, encoding="utf-8")

    def custom_params(policies: dict) -> None:
        rule = policies["rules"][0]
        rule["verification"]["params"] = {
            "decision": "ADR-0001",
            "required_status": "aceptado",
            "required_sections": ["Contexto", "Decisión"],
        }

    mutate_yaml(arch / "model" / "policies.yaml", custom_params)
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.PASS
    assert result.evidence["status"] == "aceptado"
    assert result.evidence["required_sections"] == ["Contexto", "Decisión"]


def test_custom_decisions_directory_and_subdirectory_adr(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest["decisions"].__setitem__("directory", "adrs"))
    (arch / "decisions").rename(arch / "adrs")
    nested = arch / "adrs" / "nested"
    nested.mkdir()
    adr_path_new = arch / "adrs" / "ADR-0001-example.md"
    adr_path_new.rename(nested / "ADR-0001-example.md")
    # Keep the original filename consistent with decisions.directory.
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.PASS
    assert result.evidence["file"] == "adrs/nested/ADR-0001-example.md"


def test_invalid_adr_params_are_model_validation_errors(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)

    def bad_decision(policies: dict) -> None:
        policies["rules"][0]["verification"]["params"] = {"required_status": "Aceptado"}

    mutate_yaml(arch / "model" / "policies.yaml", bad_decision)
    model = load_architecture(arch)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.NOT_VERIFIABLE
    assert any(d.code == DiagnosticCode.MODEL_VALIDATION_ERROR for d in report.diagnostics)
    assert report.exit_code == ExitCode.CONFIGURATION_ERROR


def test_custom_required_sections_missing_even_when_status_present(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    restrict_to_adr(arch)
    model = load_architecture(arch)
    from architecture_verifier.model.architecture import Policy

    policy = model.policies[0]
    params = {**policy.verification.params, "required_sections": ["Decision Record"]}
    updated = Policy(
        id=policy.id,
        title=policy.title,
        severity=policy.severity,
        verification=replace(policy.verification, params=params),
    )
    model = replace(model, policies=(updated,))
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model).verify(target)
    result = result_for(report)
    assert result.status == Status.FAIL
    assert result.evidence["missing_sections"] == ["Decision Record"]
