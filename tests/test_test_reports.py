from __future__ import annotations

import json
from pathlib import Path

import pytest

from architecture_verifier.annotations.base import TestDeclaration
from architecture_verifier.core.models import DiagnosticCode, Severity
from architecture_verifier.test_reports.correlation import correlate
from architecture_verifier.test_reports.loader import load_test_reports, split_report_entries
from architecture_verifier.test_reports.models import TestExecution, TestStatus
from architecture_verifier.test_reports.parsers import TestReportParseError, parse_test_report_text
from tests.helpers import FIXTURES_DIR, write_files

REPORTS_DIR = FIXTURES_DIR / "test-reports"


def make_decl(
    *,
    language: str,
    file: str = "tests/test_x.py",
    name: str = "test_x",
    suite: tuple[str, ...] = (),
    class_name: str | None = None,
    full_name: str | None = None,
) -> TestDeclaration:
    return TestDeclaration(
        file=file,
        line=1,
        header_line=1,
        name=name,
        identity=f"{file}::{name}",
        language=language,
        framework="test",
        suite=suite,
        class_name=class_name,
        full_name=full_name or name,
    )


def test_split_report_entries_handles_commas_newlines_and_whitespace() -> None:
    assert split_report_entries(" a.xml , b.json \n c.xml\r\n, ") == ["a.xml", "b.json", "c.xml"]


def test_load_pytest_junit_pass_fail_skipped_error(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name, expected in [
        ("pytest-pass.xml", TestStatus.PASSED),
        ("pytest-fail.xml", TestStatus.FAILED),
        ("pytest-skipped.xml", TestStatus.SKIPPED),
        ("pytest-error.xml", TestStatus.ERROR),
    ]:
        loaded = load_test_reports([REPORTS_DIR / name], target_root=target)
        assert loaded.diagnostics == []
        assert len(loaded.executions) == 1
        execution = loaded.executions[0]
        assert execution.framework == "pytest"
        assert execution.name == "test_orders_boundaries_are_covered"
        assert execution.classname == "tests.test_orders_boundaries"
        assert execution.file_path == "tests/test_orders_boundaries.py"
        assert execution.line == 8
        assert execution.status == expected
        assert execution.report_format == "junit"
    failed = load_test_reports([REPORTS_DIR / "pytest-fail.xml"], target_root=target).executions[0]
    assert failed.message is not None and "AssertionError" in failed.message


def test_load_java_and_rust_generic_junit(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    loaded_java = load_test_reports([REPORTS_DIR / "junit-java-pass.xml"], target_root=target)
    assert loaded_java.frameworks == ("junit",)
    java = loaded_java.executions[0]
    assert java.framework == "junit"
    assert java.name == "ordersBoundariesAreCovered"
    assert java.classname == "com.example.orders.OrdersBoundaryTest"
    assert java.status == TestStatus.PASSED
    assert java.file_path is None

    loaded_rust = load_test_reports([REPORTS_DIR / "junit-rust-pass.xml"], target_root=target)
    rust = loaded_rust.executions[0]
    assert rust.name == "orders_boundaries_are_covered"
    assert rust.classname == "app::tests"


def test_load_jest_and_vitest_json_and_auto_detection(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    auto_jest = load_test_reports([REPORTS_DIR / "jest-pass.json"], target_root=target)
    assert auto_jest.diagnostics == []
    assert auto_jest.frameworks == ("jest",)
    passed, pending = auto_jest.executions
    assert passed.framework == "jest"
    assert passed.report_format == "json"
    assert passed.file_path == "src/orders/orders.test.ts"
    assert passed.name == "are covered"
    assert passed.suite == ("Orders boundaries",)
    assert passed.full_name == "Orders boundaries are covered"
    assert passed.status == TestStatus.PASSED
    assert pending.status == TestStatus.SKIPPED

    auto_vitest = load_test_reports([REPORTS_DIR / "vitest-pass.json"], target_root=target)
    assert auto_vitest.frameworks == ("vitest",)
    assert auto_vitest.executions[0].framework == "vitest"
    assert auto_vitest.executions[0].status == TestStatus.PASSED

    explicit = load_test_reports(
        [REPORTS_DIR / "jest-pass.json"], framework="vitest", target_root=target
    )
    assert explicit.frameworks == ("vitest",)

    explicit_pytest_xml = load_test_reports(
        [REPORTS_DIR / "junit-java-pass.xml"], framework="pytest", target_root=target
    )
    assert explicit_pytest_xml.frameworks == ("pytest",)


def test_load_multiple_reports_comma_globs_and_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    reports = target / "reports"
    write_files(target, {"reports/a.xml": (REPORTS_DIR / "pytest-pass.xml").read_text(encoding="utf-8")})
    write_files(target, {"reports/b.json": (REPORTS_DIR / "jest-pass.json").read_text(encoding="utf-8")})
    monkeypatch.chdir(tmp_path)
    loaded = load_test_reports(["reports/*.xml,reports/*.json"], target_root=target)
    assert loaded.diagnostics == []
    assert loaded.files == ("reports/a.xml", "reports/b.json")
    assert loaded.frameworks == ("jest", "pytest")
    assert len(loaded.executions) == 3
    assert (reports / "a.xml").is_file()


def test_load_normalizes_absolute_report_file_paths(tmp_path: Path) -> None:
    target = tmp_path / "target"
    source_file = target / "tests" / "test_abs.py"
    source_file.parent.mkdir(parents=True)
    source_file.write_text("def test_x():\n    pass\n", encoding="utf-8")
    payload = {
        "testResults": [
            {
                "name": str(source_file),
                "assertionResults": [
                    {"title": "works", "fullName": "works", "ancestorTitles": [], "status": "passed"}
                ],
            }
        ]
    }
    report = target / "jest.json"
    report.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_test_reports([report], target_root=target)
    assert loaded.diagnostics == []
    assert loaded.executions[0].file_path == "tests/test_abs.py"

    # Simulate a report produced in a different checkout/job path: the suffix
    # that exists in the target is mapped; unknown files stay unmapped.
    cross_job = {
        "testResults": [
            {
                "name": "/home/runner/work/app/app/tests/test_abs.py",
                "assertionResults": [
                    {"title": "works", "fullName": "works", "ancestorTitles": [], "status": "passed"}
                ],
            },
            {
                "name": "/home/runner/work/app/app/tests/test_missing.py",
                "assertionResults": [
                    {"title": "other", "fullName": "other", "ancestorTitles": [], "status": "passed"}
                ],
            },
        ]
    }
    cross_report = target / "cross-job.json"
    cross_report.write_text(json.dumps(cross_job), encoding="utf-8")
    cross_loaded = load_test_reports([cross_report], target_root=target)
    assert cross_loaded.executions[0].file_path == "tests/test_abs.py"
    assert cross_loaded.executions[1].file_path == "/home/runner/work/app/app/tests/test_missing.py"


def test_load_missing_malformed_unreadable_and_invalid_framework_reports(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    missing = load_test_reports([tmp_path / "missing.xml"], target_root=target)
    assert missing.executions == ()
    assert missing.has_errors
    assert missing.diagnostics[0].code == DiagnosticCode.PARSE_ERROR
    assert missing.diagnostics[0].severity == Severity.ERROR
    assert "not found" in missing.diagnostics[0].message

    pattern = load_test_reports(["reports/*.xml"], target_root=target)
    assert pattern.has_errors
    assert "matched no files" in pattern.diagnostics[0].message

    malformed = load_test_reports([REPORTS_DIR / "malformed.json"], target_root=target)
    assert malformed.has_errors
    assert malformed.diagnostics[0].code == DiagnosticCode.PARSE_ERROR
    assert "Invalid JSON" in malformed.diagnostics[0].message
    assert malformed.diagnostics[0].resource.line == 1

    directory = target / "report-dir"
    directory.mkdir()
    dir_loaded = load_test_reports([directory], target_root=target)
    assert dir_loaded.has_errors
    assert "is a directory" in dir_loaded.diagnostics[0].message

    invalid_fw = load_test_reports([REPORTS_DIR / "pytest-pass.xml"], framework="nope", target_root=target)
    assert invalid_fw.has_errors
    assert invalid_fw.diagnostics[0].code == DiagnosticCode.CONFIGURATION_ERROR

    bad_xml = target / "bad.xml"
    bad_xml.write_text("<testsuite><testcase name='x'></testsuite>", encoding="utf-8")
    bad_loaded = load_test_reports([bad_xml], target_root=target)
    assert bad_loaded.has_errors
    assert "Invalid JUnit XML" in bad_loaded.diagnostics[0].message


def test_parse_rejects_json_for_pytest_and_unknown_content() -> None:
    with pytest.raises(TestReportParseError) as excinfo:
        parse_test_report_text('{"testResults": []}', "pytest")
    assert "Expected a JUnit XML report" in excinfo.value.message
    with pytest.raises(TestReportParseError):
        parse_test_report_text("plain text", "auto")
    with pytest.raises(TestReportParseError):
        parse_test_report_text("   ", "auto")
    with pytest.raises(TestReportParseError):
        parse_test_report_text('{"foo": 1}', "jest")


def test_correlate_python_by_file_and_name_with_class_suite_and_params() -> None:
    decl = make_decl(
        language="python",
        file="tests/test_x.py",
        name="test_x",
        suite=("TestX",),
        class_name="TestX",
    )
    matching = TestExecution(
        framework="pytest",
        name="test_x[param]",
        status=TestStatus.PASSED,
        file_path="tests/test_x.py",
        classname="tests.test_x.TestX",
    )
    other_file = TestExecution(
        framework="pytest",
        name="test_x",
        status=TestStatus.PASSED,
        file_path="tests/test_other.py",
        classname="tests.test_other.TestX",
    )
    outcome = correlate(decl, [other_file, matching])
    assert outcome.reason is None
    assert outcome.matches == [matching]
    assert outcome.match_details[0]["method"] == "python:file+name+class"

    wrong_class = TestExecution(
        framework="pytest",
        name="test_x",
        status=TestStatus.PASSED,
        file_path="tests/test_x.py",
        classname="tests.test_x.OtherClass",
    )
    assert correlate(decl, [wrong_class]).reason == "not_found"


def test_correlate_python_derives_file_from_classname_when_file_missing() -> None:
    decl = make_decl(language="python", file="tests/test_x.py", name="test_x")
    execution = TestExecution(
        framework="pytest",
        name="test_x",
        status=TestStatus.PASSED,
        classname="tests.test_x",
    )
    outcome = correlate(decl, [execution])
    assert outcome.reason is None
    assert outcome.match_details[0]["method"] == "python:name+classname-derived-file"
    wrong = TestExecution(
        framework="pytest",
        name="test_x",
        status=TestStatus.PASSED,
        classname="tests.test_other",
    )
    assert correlate(decl, [wrong]).reason == "not_found"


def test_correlate_java_requires_classname_or_file() -> None:
    decl = make_decl(
        language="java",
        file="src/test/java/com/example/OrdersTest.java",
        name="boundaries",
        suite=("OrdersTest",),
        class_name="com.example.OrdersTest",
    )
    good = TestExecution(
        framework="junit", name="boundaries", status=TestStatus.PASSED, classname="com.example.OrdersTest"
    )
    outcome = correlate(decl, [good])
    assert outcome.reason is None
    assert outcome.match_details[0]["method"] == "junit:classname+name"
    wrong_class = TestExecution(
        framework="junit", name="boundaries", status=TestStatus.PASSED, classname="com.example.OtherTest"
    )
    assert correlate(decl, [wrong_class]).reason == "not_found"
    by_file = TestExecution(
        framework="junit",
        name="boundaries",
        status=TestStatus.PASSED,
        file_path="src/test/java/com/example/OrdersTest.java",
    )
    assert correlate(decl, [by_file]).match_details[0]["method"] == "junit:file+name"
    nothing = TestExecution(framework="junit", name="boundaries", status=TestStatus.PASSED)
    # Same method name but no class or file identity: cannot correlate unambiguously.
    partial = correlate(decl, [nothing])
    assert partial.reason == "ambiguous"
    assert partial.match_details[0]["method"] == "ambiguous:insufficient-execution-identity"


def test_correlate_javascript_json_requires_file_and_ancestor_titles() -> None:
    decl = make_decl(
        language="typescript",
        file="src/orders/orders.test.ts",
        name="are covered",
        suite=("Orders", "boundaries"),
        full_name="Orders boundaries are covered",
    )
    good = TestExecution(
        framework="jest",
        name="are covered",
        status=TestStatus.PASSED,
        report_format="json",
        file_path="src/orders/orders.test.ts",
        suite=("Orders", "boundaries"),
        full_name="Orders boundaries are covered",
    )
    outcome = correlate(decl, [good])
    assert outcome.reason is None
    assert outcome.match_details[0]["method"] == "jest-like:file+title+ancestorTitles"
    wrong_suite = TestExecution(
        framework="jest",
        name="are covered",
        status=TestStatus.PASSED,
        report_format="json",
        file_path="src/orders/orders.test.ts",
        suite=("Orders",),
    )
    assert correlate(decl, [wrong_suite]).reason == "not_found"
    wrong_file = TestExecution(
        framework="jest",
        name="are covered",
        status=TestStatus.PASSED,
        report_format="json",
        file_path="src/billing/billing.test.ts",
        suite=("Orders", "boundaries"),
    )
    assert correlate(decl, [wrong_file]).reason == "not_found"
    no_file_json = TestExecution(
        framework="jest",
        name="are covered",
        status=TestStatus.PASSED,
        report_format="json",
        suite=("Orders", "boundaries"),
    )
    assert correlate(decl, [no_file_json]).reason == "ambiguous"


def test_correlate_javascript_junit_uses_suite_identity() -> None:
    decl = make_decl(
        language="typescript",
        file="src/orders/orders.test.ts",
        name="are covered",
        suite=("Orders",),
        full_name="Orders are covered",
    )
    junit = TestExecution(
        framework="vitest",
        name="are covered",
        status=TestStatus.PASSED,
        report_format="junit",
        classname="Orders",
    )
    outcome = correlate(decl, [junit])
    assert outcome.reason is None
    assert outcome.match_details[0]["method"] == "junit:suite+title"
    no_suite = TestExecution(
        framework="vitest", name="are covered", status=TestStatus.PASSED, report_format="junit"
    )
    # Title matches but neither file nor suite identity is present.
    assert correlate(decl, [no_suite]).reason == "ambiguous"


def test_correlate_marks_missing_identity_candidates_as_ambiguous() -> None:
    python_decl = make_decl(language="python", file="tests/test_x.py", name="test_x")
    no_identity = TestExecution(framework="pytest", name="test_x", status=TestStatus.PASSED)
    outcome = correlate(python_decl, [no_identity])
    assert outcome.reason == "ambiguous"
    assert len(outcome.matches) == 1
    assert outcome.match_details[0]["method"] == "ambiguous:insufficient-execution-identity"

    js_decl = make_decl(
        language="javascript",
        file="src/a.test.js",
        name="works",
        suite=("Suite",),
        full_name="Suite works",
    )
    js_no_file = TestExecution(
        framework="jest",
        name="works",
        status=TestStatus.PASSED,
        report_format="json",
        suite=("Suite",),
    )
    assert correlate(js_decl, [js_no_file]).reason == "ambiguous"

    rust_decl = make_decl(language="rust", file="tests/a.rs", name="works", suite=("tests",))
    rust_no_identity = TestExecution(framework="junit", name="works", status=TestStatus.PASSED)
    assert correlate(rust_decl, [rust_no_identity]).reason == "ambiguous"

    # A confirmed execution plus an unresolved same-name execution is ambiguous too.
    confirmed = TestExecution(
        framework="pytest", name="test_x", status=TestStatus.PASSED, file_path="tests/test_x.py"
    )
    mixed = correlate(python_decl, [confirmed, no_identity])
    assert mixed.reason == "ambiguous"
    assert len(mixed.matches) == 2


def test_correlate_rust_by_file_or_module_classname() -> None:
    decl = make_decl(
        language="rust",
        file="tests/orders.rs",
        name="orders_boundaries_are_covered",
        suite=("tests",),
        class_name="tests",
    )
    by_classname = TestExecution(
        framework="junit",
        name="orders_boundaries_are_covered",
        status=TestStatus.PASSED,
        classname="app::tests",
    )
    outcome = correlate(decl, [by_classname])
    assert outcome.reason is None
    assert outcome.match_details[0]["method"] == "junit:classname-module+name"
    wrong_module = TestExecution(
        framework="junit",
        name="orders_boundaries_are_covered",
        status=TestStatus.PASSED,
        classname="app::other",
    )
    assert correlate(decl, [wrong_module]).reason == "not_found"
    by_file = TestExecution(
        framework="junit",
        name="tests::orders_boundaries_are_covered",
        status=TestStatus.PASSED,
        file_path="tests/orders.rs",
    )
    assert correlate(decl, [by_file]).match_details[0]["method"] == "junit:file+name"
    wrong_prefix = TestExecution(
        framework="junit",
        name="other::orders_boundaries_are_covered",
        status=TestStatus.PASSED,
        file_path="tests/orders.rs",
    )
    assert correlate(decl, [wrong_prefix]).reason == "not_found"


def test_correlate_marks_ambiguous_matches_and_unknown_language() -> None:
    decl = make_decl(language="python", file="tests/test_x.py", name="test_x")
    first = TestExecution(
        framework="pytest", name="test_x", status=TestStatus.PASSED, file_path="tests/test_x.py"
    )
    second = TestExecution(
        framework="pytest", name="test_x[a]", status=TestStatus.FAILED, file_path="tests/test_x.py"
    )
    outcome = correlate(decl, [first, second])
    assert outcome.reason == "ambiguous"
    assert len(outcome.matches) == 2
    assert len(outcome.match_details) == 2

    unknown = make_decl(language="cobol", file="a.cob", name="test_x")
    assert correlate(unknown, [first]).reason == "not_found"
