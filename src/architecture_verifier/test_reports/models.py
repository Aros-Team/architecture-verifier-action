"""Normalized test execution model shared by report parsers and correlation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class TestStatus(StrEnum):
    """Normalized test statuses (contract section 4)."""

    __test__ = False  # Prevent pytest from collecting this enum as a test class.

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass(frozen=True)
class TestExecution:
    """One normalized test execution parsed from a framework report."""

    __test__ = False  # Prevent pytest from collecting this dataclass as a test.

    framework: str
    name: str
    status: TestStatus
    report_format: str = "junit"  # "json" | "junit"
    file_path: str | None = None
    classname: str | None = None
    suite: tuple[str, ...] = ()
    full_name: str | None = None
    report_path: str = ""
    message: str | None = None
    line: int | None = None

    def to_evidence(self) -> dict[str, object]:
        data: dict[str, object] = {
            "framework": self.framework,
            "format": self.report_format,
            "name": self.name,
            "status": str(self.status),
            "report": self.report_path,
        }
        if self.file_path is not None:
            data["file"] = self.file_path
        if self.classname is not None:
            data["classname"] = self.classname
        if self.suite:
            data["suite"] = list(self.suite)
        if self.full_name is not None:
            data["full_name"] = self.full_name
        if self.line is not None:
            data["line"] = self.line
        if self.message:
            data["message"] = self.message
        return data
