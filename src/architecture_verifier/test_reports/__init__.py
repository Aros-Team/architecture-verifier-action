"""Test report parsing, normalization and correlation."""

from architecture_verifier.test_reports.correlation import CorrelationOutcome, correlate
from architecture_verifier.test_reports.loader import (
    LoadedTestReports,
    load_test_reports,
    split_report_entries,
)
from architecture_verifier.test_reports.models import TestExecution, TestStatus
from architecture_verifier.test_reports.parsers import (
    TEST_FRAMEWORK_CHOICES,
    TestReportParseError,
    parse_test_report_text,
)

__all__ = [
    "CorrelationOutcome",
    "LoadedTestReports",
    "TEST_FRAMEWORK_CHOICES",
    "TestExecution",
    "TestReportParseError",
    "TestStatus",
    "correlate",
    "load_test_reports",
    "parse_test_report_text",
    "split_report_entries",
]
