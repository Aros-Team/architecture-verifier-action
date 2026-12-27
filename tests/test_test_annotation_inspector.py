from __future__ import annotations

import json
import xml.etree.ElementTree as ET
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
from architecture_verifier.model.architecture import ArchitectureModel, Policy, PolicyVerification
from architecture_verifier.parser import load_architecture
from tests.helpers import ARCH_EXAMPLE, write_files


@pytest.fixture(scope="module")
def example_model() -> ArchitectureModel:
    return load_architecture(ARCH_EXAMPLE)


def make_rule(
    rule_id: str,
    *,
    required: bool = True,
    severity: Severity = Severity.ERROR,
    title: str | None = None,
    strategy: str = "test-annotation",
    inspector: str | None = None,
) -> Policy:
    return Policy(
        id=rule_id,
        title=title or f"Rule {rule_id}",
        severity=severity,
        verification=PolicyVerification(strategy=strategy, inspector=inspector, required=required, params={}),
    )


def with_rules(model: ArchitectureModel, *policies: Policy) -> ArchitectureModel:
    return replace(model, policies=tuple(policies))


def result_for(report: VerificationReport, rule_id: str) -> RuleResult:
    for result in report.results:
        if result.rule_id == rule_id:
            return result
    raise AssertionError(f"Missing result for {rule_id}")


def xml_junit(
    cases: list[dict[str, Any]],
    *,
    suite_name: str = "pytest",
) -> str:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite", {"name": suite_name, "tests": str(len(cases))})
    for case in cases:
        attrs: dict[str, str] = {"name": str(case["name"])}
        for attribute in ("file", "classname", "line"):
            if case.get(attribute) is not None:
                attrs[attribute] = str(case[attribute])
        testcase = ET.SubElement(suite, "testcase", attrs)
        status = case.get("status", "passed")
        if status == "failed":
            ET.SubElement(testcase, "failure", {"message": str(case.get("message", "failed"))})
        elif status == "skipped":
            ET.SubElement(testcase, "skipped", {"message": str(case.get("message", "skipped"))})
        elif status == "error":
            ET.SubElement(testcase, "error", {"message": str(case.get("message", "error"))})
    return ET.tostring(root, encoding="unicode")


def write_report(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


PYTHON_TEST_SOURCE = """# @architecture-rule EXAMPLE-ARCH-002
def test_orders_boundaries():
    assert True
"""

PYTHON_TEST_PASS_XML = xml_junit(
    [
        {
            "name": "test_orders_boundaries",
            "file": "tests/test_orders.py",
            "classname": "tests.test_orders",
            "line": 2,
            "status": "passed",
        }
    ]
)


def python_target(tmp_path: Path, source: str = PYTHON_TEST_SOURCE) -> Path:
    target = tmp_path / "consumer"
    write_files(target, {"tests/test_orders.py": source})
    return target


def test_acceptance_01_valid_annotation_and_passed_test_is_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path)
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path], test_framework="pytest").verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.source == "test-annotation"
    assert result.resource.path == "tests/test_orders.py"
    assert result.resource.line == 1
    evidence = result.evidence
    assert evidence["file"] == "tests/test_orders.py"
    assert evidence["test"] == "test_orders_boundaries"
    assert evidence["test_identity"] == "tests/test_orders.py::test_orders_boundaries"
    assert evidence["framework"] == "pytest"
    assert evidence["execution_status"] == "passed"
    assert isinstance(evidence["match"], dict)
    assert evidence["match"]["method"] == "python:file+name"
    assert evidence["annotation"] == {
        "file": "tests/test_orders.py",
        "line": 1,
        "rule_id": "EXAMPLE-ARCH-002",
    }
    assert evidence["reports"] == [str(report_path)]
    assert report.diagnostics == []
    assert report.exit_code == ExitCode.SUCCESS
    assert report.summary.overall == "pass"


def test_acceptance_02_valid_annotation_and_failed_test_is_fail(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    failed_xml = xml_junit(
        [
            {
                "name": "test_orders_boundaries",
                "file": "tests/test_orders.py",
                "classname": "tests.test_orders",
                "status": "failed",
                "message": "AssertionError: orders imported notifications",
            }
        ]
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", failed_xml)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002", severity=Severity.ERROR))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.FAIL
    assert result.severity == Severity.ERROR
    assert result.evidence["execution_status"] == "failed"
    assert "AssertionError" in result.message
    assert result.recommendation is not None
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.diagnostics == []
    assert report.summary.overall == "fail"

    warning_report = VerificationEngine(
        with_rules(example_model, make_rule("EXAMPLE-ARCH-002", severity=Severity.WARNING)),
        test_reports=[report_path],
    ).verify(target)
    warning_result = result_for(warning_report, "EXAMPLE-ARCH-002")
    assert warning_result.status == Status.FAIL
    assert warning_result.severity == Severity.WARNING
    assert warning_report.summary.overall == "warning"
    assert warning_report.exit_code == ExitCode.SUCCESS


def test_acceptance_03_rule_without_annotation_required_is_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    write_files(target, {"src/orders/service.py": "def run():\n    return 1\n"})
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002", required=True))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "no_annotation"
    assert result.evidence["required"] is True
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.summary.overall == "fail"
    assert report.diagnostics == []


def test_required_false_without_annotation_is_skipped_and_does_not_gate(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    write_files(target, {"tests/test_orders.py": "def test_orders_boundaries():\n    pass\n"})
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002", required=False))
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.SKIPPED
    assert result.evidence["reason"] == "no_annotation"
    assert result.evidence["required"] is False
    assert report.exit_code == ExitCode.SUCCESS
    assert report.summary.overall == "pass"


def test_acceptance_04_unknown_rule_id_produces_unknown_rule(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(
        tmp_path,
        "# @architecture-rule UNKNOWN-RULE-999\ndef test_orders_boundaries():\n    pass\n",
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    unknown = [d for d in report.diagnostics if d.code == DiagnosticCode.UNKNOWN_RULE]
    assert len(unknown) == 1
    assert unknown[0].resource.path == "tests/test_orders.py"
    assert unknown[0].resource.line == 1
    assert unknown[0].evidence["rule_id"] == "UNKNOWN-RULE-999"
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_acceptance_05_annotation_outside_test_is_not_a_test(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(
        tmp_path,
        "# @architecture-rule EXAMPLE-ARCH-002\ndef helper():\n    pass\n",
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "invalid_annotation_attachment"
    not_a_test = [d for d in report.diagnostics if d.code == DiagnosticCode.NOT_A_TEST]
    assert len(not_a_test) == 1
    assert not_a_test[0].resource.path == "tests/test_orders.py"
    assert not_a_test[0].resource.line == 1
    assert report.exit_code == ExitCode.GATE_FAILURE


def test_annotation_at_file_level_without_test_is_not_a_test(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path, "# @architecture-rule EXAMPLE-ARCH-002\n\nVALUE = 1\n")
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    assert result_for(report, "EXAMPLE-ARCH-002").status == Status.NOT_VERIFIABLE
    assert [d.code for d in report.diagnostics if d.code == DiagnosticCode.NOT_A_TEST] == [
        DiagnosticCode.NOT_A_TEST
    ]


def test_acceptance_06_annotated_test_not_executed_is_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    other_xml = xml_junit(
        [
            {
                "name": "test_something_else",
                "file": "tests/test_other.py",
                "classname": "tests.test_other",
                "status": "passed",
            }
        ]
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", other_xml)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "test_not_found"
    assert result.evidence["executions_searched"] == 1
    assert result.evidence["file"] == "tests/test_orders.py"
    assert result.evidence["reports"] == [str(report_path)]
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.summary.overall == "fail"


def test_annotation_without_reports_is_not_verifiable_never_pass(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "no_test_reports"
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.diagnostics == []


def test_acceptance_07_one_test_with_multiple_rules_produces_independent_results(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(
        tmp_path,
        "# @architecture-rule RULE-ALPHA-001\n"
        "# @architecture-rule RULE-BETA-002\n"
        "def test_orders_boundaries():\n"
        "    assert True\n",
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(
        example_model,
        make_rule("RULE-ALPHA-001", severity=Severity.ERROR, title="Alpha"),
        make_rule("RULE-BETA-002", severity=Severity.WARNING, title="Beta"),
    )
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    alpha = result_for(report, "RULE-ALPHA-001")
    beta = result_for(report, "RULE-BETA-002")
    assert alpha.status == Status.PASS
    assert beta.status == Status.PASS
    assert alpha.title == "Alpha"
    assert beta.title == "Beta"
    assert alpha.resource.line == 1
    assert beta.resource.line == 2
    assert [d for d in report.diagnostics if d.code == DiagnosticCode.DUPLICATE_ANNOTATION] == []
    assert report.exit_code == ExitCode.SUCCESS


def test_acceptance_08_skipped_and_error_tests_are_not_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))

    for status, expected_reason in (("skipped", "test_skipped"), ("error", "test_error")):
        xml = xml_junit(
            [
                {
                    "name": "test_orders_boundaries",
                    "file": "tests/test_orders.py",
                    "classname": "tests.test_orders",
                    "status": status,
                    "message": "setup problem",
                }
            ]
        )
        report_path = write_report(tmp_path, f"reports/pytest-{status}.xml", xml)
        report = VerificationEngine(model, test_reports=[report_path]).verify(target)
        result = result_for(report, "EXAMPLE-ARCH-002")
        assert result.status == Status.NOT_VERIFIABLE
        assert result.evidence["execution_status"] == status
        assert result.evidence["reason"] == expected_reason
        assert report.exit_code == ExitCode.GATE_FAILURE
        assert report.summary.overall == "fail"


def test_acceptance_09_duplicate_annotations_are_diagnosed_and_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)

    repeated_same_test = python_target(
        tmp_path / "same",
        "# @architecture-rule EXAMPLE-ARCH-002\n"
        "# @architecture-rule EXAMPLE-ARCH-002\n"
        "def test_orders_boundaries():\n"
        "    pass\n",
    )
    report = VerificationEngine(model, test_reports=[report_path]).verify(repeated_same_test)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "duplicate_annotation"
    duplicates = [d for d in report.diagnostics if d.code == DiagnosticCode.DUPLICATE_ANNOTATION]
    assert len(duplicates) == 1
    assert duplicates[0].evidence["rule_id"] == "EXAMPLE-ARCH-002"
    assert len(duplicates[0].evidence["occurrences"]) == 2
    assert report.exit_code == ExitCode.GATE_FAILURE

    two_tests = python_target(
        tmp_path / "two",
        "# @architecture-rule EXAMPLE-ARCH-002\n"
        "def test_orders_boundaries():\n"
        "    pass\n"
        "\n"
        "# @architecture-rule EXAMPLE-ARCH-002\n"
        "def test_orders_boundaries_again():\n"
        "    pass\n",
    )
    two_xml = xml_junit(
        [
            {
                "name": "test_orders_boundaries",
                "file": "tests/test_orders.py",
                "classname": "tests.test_orders",
                "status": "passed",
            },
            {
                "name": "test_orders_boundaries_again",
                "file": "tests/test_orders.py",
                "classname": "tests.test_orders",
                "status": "passed",
            },
        ]
    )
    two_report = write_report(tmp_path, "reports/two.xml", two_xml)
    report_two = VerificationEngine(model, test_reports=[two_report]).verify(two_tests)
    result_two = result_for(report_two, "EXAMPLE-ARCH-002")
    assert result_two.status == Status.NOT_VERIFIABLE
    duplicates_two = [d for d in report_two.diagnostics if d.code == DiagnosticCode.DUPLICATE_ANNOTATION]
    assert len(duplicates_two) == 1
    assert len(duplicates_two[0].evidence["occurrences"]) == 2
    assert report_two.exit_code == ExitCode.GATE_FAILURE


def test_acceptance_10_ambiguous_correlation_is_not_verifiable_and_diagnosed(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    ambiguous_xml = xml_junit(
        [
            {
                "name": "test_orders_boundaries",
                "file": "tests/test_orders.py",
                "classname": "tests.test_orders",
                "status": "passed",
            },
            {
                "name": "test_orders_boundaries[param]",
                "file": "tests/test_orders.py",
                "classname": "tests.test_orders",
                "status": "failed",
                "message": "second execution",
            },
        ]
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", ambiguous_xml)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "ambiguous_test"
    assert len(result.evidence["matched_executions"]) == 2
    ambiguous = [d for d in report.diagnostics if d.code == DiagnosticCode.AMBIGUOUS_TEST]
    assert len(ambiguous) == 1
    assert ambiguous[0].resource.path == "tests/test_orders.py"
    assert ambiguous[0].resource.line == 1
    assert len(ambiguous[0].evidence["matches"]) == 2
    assert report.exit_code == ExitCode.GATE_FAILURE
    assert report.summary.overall == "fail"


def test_ambiguous_from_duplicate_report_files(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path)
    first = write_report(tmp_path, "reports/first.xml", PYTHON_TEST_PASS_XML)
    second = write_report(tmp_path, "reports/second.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[first, second]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "ambiguous_test"
    assert any(d.code == DiagnosticCode.AMBIGUOUS_TEST for d in report.diagnostics)


def test_missing_report_path_is_error_diagnostic_and_not_verifiable(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[tmp_path / "missing.xml"]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "test_report_error"
    errors = [d for d in report.diagnostics if d.severity == Severity.ERROR]
    assert len(errors) == 1
    assert errors[0].code == DiagnosticCode.PARSE_ERROR
    assert "not found" in errors[0].message
    assert report.exit_code == ExitCode.CONFIGURATION_ERROR
    assert report.summary.overall == "error"


def test_invalid_test_framework_is_configuration_error(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[], test_framework="bogus").verify(target)
    assert any(d.code == DiagnosticCode.CONFIGURATION_ERROR for d in report.diagnostics)
    assert report.exit_code == ExitCode.CONFIGURATION_ERROR


def test_annotation_in_string_literal_is_ignored(example_model: ArchitectureModel, tmp_path: Path) -> None:
    source = (
        'VALUE = "# @architecture-rule EXAMPLE-ARCH-002"\n'
        "# @architecture-rule EXAMPLE-ARCH-002\n"
        "def test_orders_boundaries():\n"
        "    pass\n"
    )
    target = python_target(tmp_path, source)
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.resource.line == 2


def test_scope_exclude_removes_annotated_test_from_annotation_scan(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    report_path = write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    config = VerifierConfig(scopes={"backend": ScopeFilter(exclude=("tests/**",))})
    report = VerificationEngine(model, config=config, test_reports=[report_path]).verify(
        target, scope="backend"
    )
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.NOT_VERIFIABLE
    assert result.evidence["reason"] == "no_annotation"
    assert report.target.scope == "backend"


def test_typescript_jest_json_annotation_correlates_to_pass(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "src/orders/orders.test.ts": (
                "// @architecture-module orders\n"
                'describe("Orders", () => {\n'
                "  // @architecture-rule EXAMPLE-ARCH-002\n"
                '  test("boundaries", () => { expect(true).toBe(true); });\n'
                "});\n"
            )
        },
    )
    payload = {
        "testResults": [
            {
                "name": str(target / "src/orders/orders.test.ts"),
                "assertionResults": [
                    {
                        "ancestorTitles": ["Orders"],
                        "fullName": "Orders boundaries",
                        "status": "passed",
                        "title": "boundaries",
                        "failureMessages": [],
                    }
                ],
            }
        ]
    }
    report_path = write_report(tmp_path, "reports/jest.json", json.dumps(payload))
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path], test_framework="auto").verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.evidence["framework"] == "jest"
    assert result.evidence["test"] == "boundaries"
    assert result.evidence["declaration"]["suite"] == ["Orders"]
    assert result.evidence["file"] == "src/orders/orders.test.ts"
    assert report.exit_code == ExitCode.SUCCESS


def test_vitest_json_annotation_correlates_to_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "src/orders/orders.test.ts": (
                "// @architecture-rule EXAMPLE-ARCH-002\n"
                'test("boundaries", () => { expect(true).toBe(true); });\n'
            )
        },
    )
    payload = {
        "snapshot": {"total": 0},
        "testResults": [
            {
                "name": "src/orders/orders.test.ts",
                "assertionResults": [
                    {
                        "ancestorTitles": [],
                        "fullName": "boundaries",
                        "status": "passed",
                        "title": "boundaries",
                    }
                ],
            }
        ],
    }
    report_path = write_report(tmp_path, "reports/vitest.json", json.dumps(payload))
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path], test_framework="vitest").verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.evidence["framework"] == "vitest"


def test_java_junit_annotation_correlates_to_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "src/test/java/com/example/orders/OrdersBoundaryTest.java": (
                "package com.example.orders;\n"
                "import org.junit.jupiter.api.Test;\n"
                "class OrdersBoundaryTest {\n"
                "    // @architecture-rule EXAMPLE-ARCH-002\n"
                "    @Test\n"
                "    void ordersBoundariesAreCovered() {\n"
                "        assertTrue(true);\n"
                "    }\n"
                "}\n"
            )
        },
    )
    report_path = write_report(
        tmp_path,
        "reports/surefire.xml",
        '<?xml version="1.0"?><testsuite name="com.example.orders.OrdersBoundaryTest">'
        '<testcase name="ordersBoundariesAreCovered" classname="com.example.orders.OrdersBoundaryTest"/></testsuite>',
    )
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path], test_framework="auto").verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.evidence["test"] == "ordersBoundariesAreCovered"
    assert result.evidence["framework"] == "junit"


def test_rust_junit_annotation_correlates_to_pass(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = tmp_path / "consumer"
    write_files(
        target,
        {
            "tests/orders.rs": (
                "// @architecture-rule EXAMPLE-ARCH-002\n"
                "#[test]\n"
                "fn orders_boundaries_are_covered() {\n"
                "    assert_eq!(1 + 1, 2);\n"
                "}\n"
            )
        },
    )
    report_path = write_report(
        tmp_path,
        "reports/nextest.xml",
        '<?xml version="1.0"?><testsuite name="orders">'
        '<testcase name="orders_boundaries_are_covered" classname="orders"/></testsuite>',
    )
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(model, test_reports=[report_path], test_framework="auto").verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert result.evidence["framework"] == "junit"
    assert result.evidence["file"] == "tests/orders.rs"


def test_test_report_glob_is_expanded_by_engine(example_model: ArchitectureModel, tmp_path: Path) -> None:
    target = python_target(tmp_path)
    write_report(tmp_path, "reports/pytest.xml", PYTHON_TEST_PASS_XML)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002"))
    report = VerificationEngine(
        model, test_reports=[tmp_path / "reports" / "*.xml"]
    ).verify(target)
    result = result_for(report, "EXAMPLE-ARCH-002")
    assert result.status == Status.PASS
    assert report.exit_code == ExitCode.SUCCESS


def test_fail_on_warning_with_failing_warning_severity_test_rule(
    example_model: ArchitectureModel, tmp_path: Path
) -> None:
    target = python_target(tmp_path)
    failed_xml = xml_junit(
        [
            {
                "name": "test_orders_boundaries",
                "file": "tests/test_orders.py",
                "status": "failed",
            }
        ]
    )
    report_path = write_report(tmp_path, "reports/pytest.xml", failed_xml)
    model = with_rules(example_model, make_rule("EXAMPLE-ARCH-002", severity=Severity.WARNING))
    report = VerificationEngine(model, test_reports=[report_path]).verify(target, fail_on=FailOn.WARNING)
    assert result_for(report, "EXAMPLE-ARCH-002").status == Status.FAIL
    assert report.exit_code == ExitCode.GATE_FAILURE
