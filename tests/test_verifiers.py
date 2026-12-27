from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from architecture_verifier.core.config import ScopeFilter, VerifierConfig
from architecture_verifier.core.engine import VerificationEngine
from architecture_verifier.core.models import (
    DiagnosticCode,
    ExitCode,
    FailOn,
    RuleResult,
    Severity,
    Status,
    VerificationReport,
)
from architecture_verifier.errors import ConfigError
from architecture_verifier.identification import AnnotationValue, SourceAnnotations, StaticAnnotationSource
from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.model.architecture import ArchitectureModel, Policy, PolicyVerification
from architecture_verifier.parser import load_architecture
from architecture_verifier.rules import default_registry
from tests.helpers import ARCH_EXAMPLE, copy_target, write_files


@pytest.fixture(scope="module")
def example_model() -> ArchitectureModel:
    return load_architecture(ARCH_EXAMPLE)


def model_with_rules(model: ArchitectureModel, *rule_ids: str) -> ArchitectureModel:
    policies: list[Policy] = []
    for rule_id in rule_ids:
        policy = model.policy_by_id(rule_id)
        assert policy is not None, rule_id
        policies.append(policy)
    return replace(model, policies=tuple(policies))


def make_policy(
    rule_id: str,
    strategy: str,
    inspector: str | None,
    *,
    required: bool = True,
    severity: Severity = Severity.ERROR,
    params: dict[str, Any] | None = None,
) -> Policy:
    return Policy(
        id=rule_id,
        title=f"Rule {rule_id}",
        severity=severity,
        verification=PolicyVerification(strategy=strategy, inspector=inspector, required=required, params=params or {}),
    )


def make_clean_target(tmp_path: Path, name: str = "clean-target") -> Path:
    target = tmp_path / name
    write_files(
        target,
        {
            "src/orders/service.py": (
                "from billing.invoices import build_invoice\n"
                "from catalog.pricing import price\n"
            ),
            "src/billing/invoices.py": "def build_invoice(ref: str) -> str:\n    return ref\n",
            "src/catalog/pricing.py": "def price(sku: str) -> str:\n    return sku\n",
            "src/domain/entity.py": "class Entity:\n    pass\n",
            "src/notifications/sender.py": "def send() -> None:\n    pass\n",
        },
    )
    return target


def result_for(report: VerificationReport, rule_id: str) -> RuleResult:
    for result in report.results:
        if result.rule_id == rule_id:
            return result
    raise AssertionError(f"Missing result for {rule_id}")


def test_module_dependencies_fail_with_evidence(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = copy_target(tmp_path)
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target, fail_on=FailOn.ERROR)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.FAIL
    assert result.severity == Severity.ERROR
    assert result.source == "module-dependencies"
    assert result.resource.path == "src/orders/service.py"
    assert result.resource.line == 7
    violations = result.evidence["violations"]
    assert isinstance(violations, list) and len(violations) == 1
    violation = violations[0]
    assert violation["file"] == "src/orders/service.py"
    assert violation["line"] == 7
    assert violation["import"] == "notifications.sender"
    assert violation["statement"] == "from notifications.sender import send_order_confirmation"
    assert violation["target_module"] == "notifications"
    assert violation["source_module"] == "orders"
    assert violation["language"] == "python"
    assert result.evidence["scanned_files"] == 1
    assert result.evidence["imports_scanned"] == 1
    assert "orders" in result.message and "notifications" in result.message
    assert result.recommendation is not None
    assert report.summary.overall == "fail"
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.diagnostics == []


def test_module_dependencies_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = make_clean_target(tmp_path)
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.PASS
    assert result.evidence["violations"] == []
    assert result.evidence["scanned_files"] == 1
    assert result.evidence["imports_scanned"] == 2
    assert result.evidence["evaluated_files"] == {"orders": ["src/orders/service.py"]}
    assert "no forbidden module dependencies found" in result.message
    assert report.summary.overall == "pass"
    assert report.summary.counts[Status.PASS] == 1
    assert report.exit_code == ExitCode.SUCCESS
    assert report.diagnostics == []


def test_module_dependencies_not_verifiable_without_source_files(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(target, {"src/notifications/sender.py": "def send() -> None:\n    pass\n"})
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert isinstance(unverified, list) and len(unverified) == 1
    assert unverified[0]["reason"] == "no_source_files"
    assert "no source files identified for module 'orders'" in result.message
    assert report.summary.overall == "fail"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_source_annotation_conflict_makes_rule_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = make_clean_target(tmp_path)
    annotations = StaticAnnotationSource(
        {"src/orders/service.py": SourceAnnotations(modules=(AnnotationValue("billing", line=1),))}
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model, annotation_source=annotations).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert unverified[0]["reason"] == "conflicting_source_identification"
    assert "src/orders/service.py" in unverified[0]["files"]
    conflict_diags = [d for d in report.diagnostics if d.code == DiagnosticCode.IDENTIFICATION_CONFLICT]
    assert conflict_diags
    assert any(d.resource.path == "src/orders/service.py" for d in conflict_diags)
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_target_annotation_conflict_makes_rule_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = copy_target(tmp_path)
    annotations = StaticAnnotationSource(
        {"src/notifications/sender.py": SourceAnnotations(modules=(AnnotationValue("catalog", line=1),))}
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model, annotation_source=annotations).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    matching = [item for item in unverified if item["reason"] == "conflicting_target_identification"]
    assert matching
    assert matching[0]["file"] == "src/orders/service.py"
    assert matching[0]["import"] == "notifications.sender"
    assert matching[0]["candidates"] == ["catalog", "notifications"]
    conflicts = [d for d in report.diagnostics if d.code == DiagnosticCode.IDENTIFICATION_CONFLICT]
    assert any(d.resource.path == "src/notifications/sender.py" for d in conflicts)
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_parse_error_in_source_file_makes_rule_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/good.py": "from billing.invoices import x\n",
            "src/orders/broken.py": "def broken(:\n    pass\n",
            "src/billing/invoices.py": "",
        },
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert unverified[0]["reason"] == "unparseable_source_files"
    assert unverified[0]["files"] == ["src/orders/broken.py"]
    parse_diags = [d for d in report.diagnostics if d.code == DiagnosticCode.PARSE_ERROR]
    assert len(parse_diags) == 1
    assert parse_diags[0].resource.path == "src/orders/broken.py"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_parse_error_outside_source_module_does_not_block_pass(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/service.py": "from billing.invoices import x\n",
            "src/billing/invoices.py": "",
            "src/catalog/broken.py": "def broken(:\n",
        },
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.PASS
    assert any(d.code == DiagnosticCode.PARSE_ERROR and d.resource.path == "src/catalog/broken.py" for d in report.diagnostics)
    assert report.exit_code == ExitCode.SUCCESS


def test_ambiguous_target_prefix_makes_rule_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/service.py": "from notifications.sender import send\n",
            "src/notifications/sender.py": "",
        },
    )
    modules = dict(example_model.identification.modules)
    orders_conventions = modules["orders"]
    modules["orders"] = replace(
        orders_conventions,
        import_prefixes=(*orders_conventions.import_prefixes, "notifications"),
    )
    identification = replace(example_model.identification, modules=modules)
    orders_policy = example_model.policy_by_id("EXAMPLE-ARCH-001")
    assert orders_policy is not None
    model = replace(example_model, identification=identification, policies=(orders_policy,))
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert any(item["reason"] == "conflicting_target_identification" for item in unverified)
    assert any(d.code == DiagnosticCode.IDENTIFICATION_CONFLICT for d in report.diagnostics)
    assert any("Ambiguous module identification" in d.message for d in report.diagnostics)
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_layers_fail_with_target_file_evidence(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = copy_target(tmp_path)
    model = model_with_rules(example_model, "EXAMPLE-ARCH-003")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-003")
    assert result.status == Status.FAIL
    assert result.source == "layers"
    assert result.resource.path == "src/catalog/service.py"
    assert result.resource.line == 7
    violations = result.evidence["violations"]
    assert len(violations) == 1
    violation = violations[0]
    assert violation["source_layer"] == "domain"
    assert violation["target_layer"] == "application"
    assert violation["target_file"] == "src/billing/invoices.py"
    assert violation["import"] == "billing.invoices"
    assert "domain" in result.message and "application" in result.message
    assert report.summary.overall == "fail"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_layers_fail_via_layer_import_prefix(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/catalog/service.py": "import application.jobs\n",
            "src/domain/entity.py": "class Entity:\n    pass\n",
        },
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-003")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-003")
    assert result.status == Status.FAIL
    violation = result.evidence["violations"][0]
    assert violation["source_layer"] == "domain"
    assert violation["target_layer"] == "application"
    assert violation["import"] == "application.jobs"
    assert "target_file" not in violation


def test_layers_pass_and_not_verifiable_without_domain_files(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    model = model_with_rules(example_model, "EXAMPLE-ARCH-003")
    clean_report = VerificationEngine(model).verify(make_clean_target(tmp_path, "clean"))
    clean_result = result_for(clean_report, "EXAMPLE-ARCH-003")
    assert clean_result.status == Status.PASS
    assert clean_result.evidence["violations"] == []
    assert clean_result.evidence["scanned_files"] == 2
    assert clean_report.exit_code == ExitCode.SUCCESS

    no_domain = tmp_path / "only-orders"
    write_files(no_domain, {"src/orders/service.py": "from billing.invoices import x\n"})
    report = VerificationEngine(model).verify(no_domain)
    result = result_for(report, "EXAMPLE-ARCH-003")
    assert result.status == Status.NOT_VERIFIABLE
    assert "no source files identified for layer 'domain'" in result.message
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_layers_target_annotation_conflict_makes_rule_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/catalog/service.py": "from notifications.sender import send\n",
            "src/notifications/sender.py": "",
        },
    )
    annotations = StaticAnnotationSource(
        {"src/notifications/sender.py": SourceAnnotations(layers=(AnnotationValue("domain", line=1),))}
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-003")
    report = VerificationEngine(model, annotation_source=annotations).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-003")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert any(item["reason"] == "conflicting_target_identification" for item in unverified)
    assert any(d.code == DiagnosticCode.IDENTIFICATION_CONFLICT for d in report.diagnostics)
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_excluded_files_are_not_scanned(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/service.py": "from billing.invoices import x\n",
            "src/orders/web/node_modules/evil.py": "from notifications.sender import send\n",
            "src/billing/invoices.py": "",
            "src/notifications/sender.py": "",
        },
    )
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.PASS
    assert result.evidence["scanned_files"] == 1
    assert result.evidence["imports_scanned"] == 1


def test_unavailable_inspectors_and_unknown_strategies(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "empty-target"
    target.mkdir()
    policies = (
        make_policy(
            "CUSTOM-TF-001",
            "static-analysis",
            "terraform",
            required=True,
            params={"forbidden_resource_types": ["example_forbidden_resource"]},
        ),
        make_policy("CUSTOM-API-001", "api-contracts", None, required=True),
        make_policy("CUSTOM-API-IO-001", "api-contracts", "io", required=True),
        make_policy("CUSTOM-MYSTERY-001", "mystery", None, required=True),
        make_policy("CUSTOM-UNKNOWN-INS-001", "static-analysis", "unknown-inspector", required=True),
    )
    model = replace(example_model, policies=policies)
    report = VerificationEngine(model).verify(target)
    by_id = {result.rule_id: result for result in report.results}

    tf_required = by_id["CUSTOM-TF-001"]
    assert tf_required.status == Status.NOT_VERIFIABLE
    assert tf_required.source == "terraform"
    assert "Cannot verify Terraform resource types" in tf_required.message
    assert tf_required.evidence["unverified"][0]["reason"] == "terraform_path_missing"

    api = by_id["CUSTOM-API-001"]
    assert api.status == Status.NOT_VERIFIABLE
    assert api.source == "interfaces"
    assert "interfaces" in api.message
    assert api.evidence["available"] is False

    api_io = by_id["CUSTOM-API-IO-001"]
    assert api_io.status == Status.NOT_VERIFIABLE
    assert api_io.source == "io"
    assert api_io.evidence["available"] is False

    mystery = by_id["CUSTOM-MYSTERY-001"]
    assert mystery.status == Status.NOT_VERIFIABLE
    assert mystery.source == "mystery"
    assert "does not specify an inspector" in mystery.message

    unknown = by_id["CUSTOM-UNKNOWN-INS-001"]
    assert unknown.status == Status.NOT_VERIFIABLE
    assert unknown.source == "unknown-inspector"

    unavailable = [d for d in report.diagnostics if d.code == DiagnosticCode.INSPECTOR_UNAVAILABLE]
    assert len(unavailable) == 4
    assert all(d.severity == Severity.WARNING for d in unavailable)
    assert any(
        d.code == DiagnosticCode.PARSE_ERROR and "infrastructure/terraform" in d.message
        for d in report.diagnostics
    )
    assert report.summary.counts[Status.NOT_VERIFIABLE] == 5
    assert report.summary.counts[Status.SKIPPED] == 0
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_optional_unavailable_inspector_does_not_fail_gate(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "empty-target"
    target.mkdir()
    policies = (make_policy("CUSTOM-OPT-001", "api-contracts", "interfaces", required=False),)
    model = replace(example_model, policies=policies)
    report = VerificationEngine(model).verify(target)
    result = report.results[0]
    assert result.status == Status.SKIPPED
    assert report.exit_code == ExitCode.SUCCESS
    assert report.summary.overall == "warning"
    diagnostics = [d for d in report.diagnostics if d.code == DiagnosticCode.INSPECTOR_UNAVAILABLE]
    assert len(diagnostics) == 1


def test_engine_wraps_unexpected_inspector_exception_as_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    class ExplodingInspector:
        name = "explode"

        def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
            raise RuntimeError("boom")

    registry = default_registry()
    registry.register("boom-strategy", ExplodingInspector())
    policies = (make_policy("CUSTOM-BOOM-001", "boom-strategy", "explode", required=True),)
    model = replace(example_model, policies=policies)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model, registry=registry).verify(target)
    result = report.results[0]
    assert result.status == Status.NOT_VERIFIABLE
    assert "failed unexpectedly" in result.message
    assert any(d.code == DiagnosticCode.INSPECTOR_ERROR for d in report.diagnostics)
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_registry_extension_custom_inspector(example_model: ArchitectureModel, tmp_path: Path) -> None:
    class PassingInspector:
        name = "always-pass"

        def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
            return InspectorOutcome(status=Status.PASS, message="custom inspector ok", evidence={"ok": True})

    registry = default_registry()
    registry.register("custom-strategy", PassingInspector())
    policies = (make_policy("CUSTOM-PASS-001", "custom-strategy", "always-pass"),)
    model = replace(example_model, policies=policies)
    target = tmp_path / "empty-target"
    target.mkdir()
    report = VerificationEngine(model, registry=registry).verify(target)
    result = report.results[0]
    assert result.status == Status.PASS
    assert result.source == "always-pass"
    assert result.evidence == {"ok": True}
    assert report.exit_code == ExitCode.SUCCESS


def test_engine_missing_target_raises_config_error(example_model: ArchitectureModel, tmp_path: Path) -> None:
    engine = VerificationEngine(example_model)
    with pytest.raises(ConfigError) as excinfo:
        engine.verify(tmp_path / "missing-target")
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.CONFIGURATION_ERROR
    file_target = tmp_path / "file.txt"
    file_target.write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError):
        engine.verify(file_target)


def test_scope_filter_restricts_scanned_files(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = copy_target(tmp_path)
    model = model_with_rules(example_model, "EXAMPLE-ARCH-001")
    config = VerifierConfig(scopes={"notifications": ScopeFilter(include=("src/notifications/**",))})
    engine = VerificationEngine(model, config=config)

    scoped_report = engine.verify(target, scope="notifications")
    scoped_result = result_for(scoped_report, "EXAMPLE-ARCH-001")
    assert scoped_result.status == Status.NOT_VERIFIABLE
    assert scoped_report.target.scope == "notifications"

    all_report = engine.verify(target, scope="all")
    assert result_for(all_report, "EXAMPLE-ARCH-001").status == Status.FAIL
