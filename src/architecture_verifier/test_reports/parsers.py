"""Parsers for pytest JUnit XML, Jest/Vitest JSON and generic JUnit XML.

All parsers only read data; nothing is executed. Output executions carry the
framework label, normalized status, test identity fields and raw report
location (``report_path`` is filled by the loader).
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from typing import Any

from architecture_verifier.test_reports.models import TestExecution, TestStatus

TEST_FRAMEWORK_CHOICES: tuple[str, ...] = ("auto", "pytest", "jest", "vitest", "junit")


class TestReportParseError(Exception):
    """Raised when a test report cannot be parsed."""

    __test__ = False  # Prevent pytest from collecting this exception class.

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _status_from_jest(raw: Any) -> TestStatus:
    if raw == "passed":
        return TestStatus.PASSED
    if raw == "failed":
        return TestStatus.FAILED
    if raw in ("pending", "skipped", "todo", "disabled"):
        return TestStatus.SKIPPED
    return TestStatus.ERROR


def _parse_jest_like_json(document: Any, framework: str) -> list[TestExecution]:
    if not isinstance(document, dict):
        raise TestReportParseError("JSON test report must be an object with a 'testResults' list")
    results_raw = document.get("testResults")
    if not isinstance(results_raw, list):
        raise TestReportParseError("JSON test report is missing a 'testResults' list")
    executions: list[TestExecution] = []
    for result_index, suite in enumerate(results_raw):
        if not isinstance(suite, dict):
            raise TestReportParseError(f"testResults[{result_index}] must be an object")
        suite_name = suite.get("name")
        file_path = suite_name if isinstance(suite_name, str) and suite_name else None
        assertion_results = suite.get("assertionResults", [])
        if not isinstance(assertion_results, list):
            raise TestReportParseError(f"testResults[{result_index}].assertionResults must be a list")
        for assertion_index, assertion in enumerate(assertion_results):
            if not isinstance(assertion, dict):
                raise TestReportParseError(
                    f"testResults[{result_index}].assertionResults[{assertion_index}] must be an object"
                )
            title = assertion.get("title")
            full_name = assertion.get("fullName")
            if not isinstance(title, str) or not title:
                if isinstance(full_name, str) and full_name:
                    title = full_name
                else:
                    raise TestReportParseError(
                        f"testResults[{result_index}].assertionResults[{assertion_index}] has no title"
                    )
            ancestor_raw = assertion.get("ancestorTitles", [])
            if isinstance(ancestor_raw, list) and all(isinstance(item, str) for item in ancestor_raw):
                ancestor_titles = tuple(ancestor_raw)
            else:
                ancestor_titles = ()
            failures = assertion.get("failureMessages")
            message: str | None = None
            if isinstance(failures, list):
                texts = [item for item in failures if isinstance(item, str) and item]
                if texts:
                    message = texts[0]
            status = _status_from_jest(assertion.get("status"))
            executions.append(
                TestExecution(
                    framework=framework,
                    name=title,
                    status=status,
                    report_format="json",
                    file_path=file_path,
                    suite=ancestor_titles,
                    full_name=full_name if isinstance(full_name, str) else None,
                    message=message,
                )
            )
    return executions


def _parse_junit_xml(text: str, framework: str) -> list[TestExecution]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        position = getattr(exc, "position", None)
        line = int(position[0]) if position and len(position) > 0 else None
        raise TestReportParseError(f"Invalid JUnit XML: {exc}", line=line) from exc

    testcases = [element for element in root.iter() if _local_name(element.tag) == "testcase"]
    suites = [element for element in root.iter() if _local_name(element.tag) == "testsuite"]

    resolved_framework = framework
    if framework == "auto":
        hints = [str(suite.attrib.get("name", "")).lower() for suite in suites]
        has_file_attr = any("file" in testcase.attrib for testcase in testcases)
        if any("vitest" in hint for hint in hints):
            resolved_framework = "vitest"
        elif has_file_attr or any("pytest" in hint for hint in hints):
            resolved_framework = "pytest"
        else:
            resolved_framework = "junit"

    executions: list[TestExecution] = []
    for index, testcase in enumerate(testcases):
        name = testcase.attrib.get("name")
        if not name:
            raise TestReportParseError(f"testcase[{index}] is missing required 'name' attribute")
        classname = testcase.attrib.get("classname") or None
        file_attr = testcase.attrib.get("file") or None
        line_attr: int | None = None
        raw_line = testcase.attrib.get("line")
        if raw_line is not None:
            try:
                line_attr = int(raw_line)
            except ValueError:
                line_attr = None

        has_error = False
        has_failure = False
        has_skipped = False
        message: str | None = None
        for child in testcase:
            child_name = _local_name(child.tag)
            if child_name == "error":
                has_error = True
                message = message or child.attrib.get("message") or (child.text or "").strip() or None
            elif child_name == "failure":
                has_failure = True
                message = message or child.attrib.get("message") or (child.text or "").strip() or None
            elif child_name == "skipped":
                has_skipped = True
                message = message or child.attrib.get("message") or (child.text or "").strip() or None
        if has_error:
            status = TestStatus.ERROR
        elif has_failure:
            status = TestStatus.FAILED
        elif has_skipped:
            status = TestStatus.SKIPPED
        else:
            raw_status = (testcase.attrib.get("status") or "").lower()
            if raw_status in ("failed", "failure"):
                status = TestStatus.FAILED
            elif raw_status in ("error",):
                status = TestStatus.ERROR
            elif raw_status in ("skipped", "disabled", "pending"):
                status = TestStatus.SKIPPED
            else:
                status = TestStatus.PASSED

        full_name = f"{classname}.{name}" if classname else name
        executions.append(
            TestExecution(
                framework=resolved_framework,
                name=name,
                status=status,
                report_format="junit",
                file_path=file_attr,
                classname=classname,
                full_name=full_name,
                message=message,
                line=line_attr,
            )
        )
    return executions


def parse_test_report_text(text: str, framework: str, *, filename: str = "") -> list[TestExecution]:
    """Parse report text according to ``framework`` (``auto`` or explicit)."""
    if framework not in TEST_FRAMEWORK_CHOICES:
        raise TestReportParseError(f"Unsupported test framework '{framework}'")
    stripped = text.lstrip("\ufeff \t\r\n")
    if not stripped:
        raise TestReportParseError("Test report is empty")
    if stripped.startswith("<"):
        return _parse_junit_xml(text, framework)
    if stripped.startswith("{") or stripped.startswith("["):
        if framework in ("pytest", "junit"):
            raise TestReportParseError(
                f"Expected a JUnit XML report for framework '{framework}', got JSON"
            )
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TestReportParseError(f"Invalid JSON test report: {exc.msg}", line=exc.lineno) from exc
        resolved = framework
        if resolved == "auto":
            is_vitest = isinstance(document, dict) and (
                "snapshot" in document or "vitest" in filename.lower()
            )
            resolved = "vitest" if is_vitest else "jest"
        return _parse_jest_like_json(document, resolved)
    raise TestReportParseError("Unrecognized test report format (expected JUnit XML or Jest/Vitest JSON)")
