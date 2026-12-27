from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from architecture_verifier.annotations.source import FileAnnotationSource
from architecture_verifier.core.config import ScopeFilter, VerifierConfig
from architecture_verifier.core.engine import VerificationEngine
from architecture_verifier.core.models import (
    DiagnosticCode,
    ExitCode,
    RuleResult,
    Status,
    VerificationReport,
)
from architecture_verifier.model.architecture import ArchitectureModel
from architecture_verifier.parser import load_architecture
from tests.helpers import ARCH_EXAMPLE, write_files


@pytest.fixture(scope="module")
def example_model() -> ArchitectureModel:
    return load_architecture(ARCH_EXAMPLE)


def rules_model(model: ArchitectureModel, *rule_ids: str) -> ArchitectureModel:
    policies = []
    for rule_id in rule_ids:
        policy = model.policy_by_id(rule_id)
        assert policy is not None, rule_id
        policies.append(policy)
    return replace(model, policies=tuple(policies))


def result_for(report: VerificationReport, rule_id: str) -> RuleResult:
    for result in report.results:
        if result.rule_id == rule_id:
            return result
    raise AssertionError(f"missing result {rule_id}")


def test_real_source_module_and_layer_annotations_identify_file_without_conventions(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "lib/legacy.py": (
                "# @architecture-module orders\n"
                "from notifications.sender import send\n"
            ),
            "src/notifications/sender.py": "def send() -> None:\n    pass\n",
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.FAIL
    assert result.evidence["evaluated_files"] == {"orders": ["lib/legacy.py"]}
    violation = result.evidence["violations"][0]
    assert violation["file"] == "lib/legacy.py"
    assert violation["source_module"] == "orders"

    target_layer = tmp_path / "target-layer"
    write_files(
        target_layer,
        {
            "lib/legacy.py": (
                "# @architecture-layer domain\n"
                "from billing.invoices import x\n"
            ),
            "src/billing/invoices.py": "",
        },
    )
    layer_report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-003")).verify(target_layer)
    layer_result = result_for(layer_report, "EXAMPLE-ARCH-003")
    assert layer_result.status == Status.FAIL
    assert layer_result.evidence["violations"][0]["source_layer"] == "domain"
    assert layer_result.evidence["violations"][0]["target_layer"] == "application"


def test_real_source_annotation_conflicting_with_convention_is_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/service.py": (
                "# @architecture-module billing\n"
                "from catalog.pricing import price\n"
            ),
            "src/billing/invoices.py": "",
            "src/catalog/pricing.py": "",
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    unverified = result.evidence["unverified"]
    assert any(item["reason"] == "conflicting_source_identification" for item in unverified)
    conflicts = [d for d in report.diagnostics if d.code == DiagnosticCode.IDENTIFICATION_CONFLICT]
    assert len(conflicts) == 1
    assert conflicts[0].resource.path == "src/orders/service.py"
    assert conflicts[0].evidence["dimension"] == "module"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_annotation_in_string_literal_does_not_identify_file(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "lib/legacy.py": (
                '"""# @architecture-module orders"""\n'
                'NOTE = "# @architecture-module orders"\n'
                "from notifications.sender import send\n"
            ),
            "src/notifications/sender.py": "",
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["unverified"][0]["reason"] == "no_source_files"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_javascript_real_source_annotations_are_language_aware(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "web/app.tsx": (
                'const note = "// @architecture-module catalog";\n'
                "/* @architecture-module orders */\n"
                "import { send } from '@/modules/notifications/api';\n"
            ),
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.FAIL
    assert result.evidence["violations"][0]["file"] == "web/app.tsx"
    assert result.evidence["violations"][0]["source_module"] == "orders"
    assert result.evidence["violations"][0]["target_module"] == "notifications"


def test_unknown_module_annotation_gives_invalid_annotation_and_conflict(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/orders/service.py": (
                "# @architecture-module ghost\n"
                "from catalog.pricing import price\n"
            ),
            "src/catalog/pricing.py": "",
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    codes = {d.code for d in report.diagnostics}
    assert DiagnosticCode.INVALID_ANNOTATION in codes
    assert DiagnosticCode.IDENTIFICATION_CONFLICT in codes
    invalid = next(d for d in report.diagnostics if d.code == DiagnosticCode.INVALID_ANNOTATION)
    assert invalid.resource.path == "src/orders/service.py"
    assert invalid.resource.line == 1
    assert invalid.evidence["value"] == "ghost"


def test_multiple_annotations_on_one_file_conflict_and_are_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "lib/legacy.py": (
                "# @architecture-layer domain\n"
                "# @architecture-layer application\n"
                "from notifications.sender import send\n"
            ),
            "src/notifications/sender.py": "",
        },
    )
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-003")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-003")
    assert result.status == Status.NOT_VERIFIABLE
    assert any(d.code == DiagnosticCode.IDENTIFICATION_CONFLICT for d in report.diagnostics)


def test_excluded_annotated_file_is_ignored_by_annotation_source(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "web/node_modules/pkg/service.py": (
                "# @architecture-module orders\n"
                "from notifications.sender import send\n"
            ),
            "src/notifications/sender.py": "",
        },
    )
    source = FileAnnotationSource(
        target,
        known_module_ids=example_model.module_ids,
        known_layer_ids=example_model.layer_ids,
        known_rule_ids=frozenset(policy.id for policy in example_model.policies),
        exclude_globs=example_model.identification.exclude,
    )
    assert source.annotations_for("web/node_modules/pkg/service.py").modules == ()
    report = VerificationEngine(rules_model(example_model, "EXAMPLE-ARCH-001")).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["unverified"][0]["reason"] == "no_source_files"


def test_config_scope_exclude_removes_annotated_file_from_identification(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "lib/legacy.py": (
                "# @architecture-module orders\n"
                "from notifications.sender import send\n"
            ),
            "src/notifications/sender.py": "",
        },
    )
    config = VerifierConfig(scopes={"backend": ScopeFilter(include=("src/**",))})
    report = VerificationEngine(
        rules_model(example_model, "EXAMPLE-ARCH-001"), config=config
    ).verify(target, scope="backend")
    result = result_for(report, "EXAMPLE-ARCH-001")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["unverified"][0]["reason"] == "no_source_files"


def test_unknown_model_id_is_diagnosed_even_without_dependency_policies(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "lib/legacy.py": (
                "# @architecture-module ghost\n"
                "# @architecture-layer phantom\n"
                "VALUE = 1\n"
            )
        },
    )
    model = replace(example_model, policies=())
    report = VerificationEngine(model).verify(target)
    assert report.results == []
    invalid = [d for d in report.diagnostics if d.code == DiagnosticCode.INVALID_ANNOTATION]
    assert {d.evidence.get("value") for d in invalid} == {"ghost", "phantom"}
    assert any(d.code == DiagnosticCode.IDENTIFICATION_CONFLICT for d in report.diagnostics)


def test_java_and_rust_comments_feed_identification(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    write_files(
        target,
        {
            "src/test/java/com/example/orders/OrdersTest.java": (
                "// @architecture-module orders\n"
                "package com.example.orders;\n"
                "class OrdersTest {}\n"
            ),
            "lib/legacy.rs": (
                "// @architecture-module billing\n"
                "// @architecture-layer application\n"
                "pub fn run() {}\n"
            ),
        },
    )
    source = FileAnnotationSource(
        target,
        known_module_ids=example_model.module_ids,
        known_layer_ids=example_model.layer_ids,
        known_rule_ids=frozenset(policy.id for policy in example_model.policies),
    )
    ident = source.annotations_for("src/test/java/com/example/orders/OrdersTest.java")
    assert [value.value for value in ident.modules] == ["orders"]
    assert [value.value for value in ident.layers] == []
    rust_ident = source.annotations_for("lib/legacy.rs")
    assert [value.value for value in rust_ident.modules] == ["billing"]
    assert [value.value for value in rust_ident.layers] == ["application"]
