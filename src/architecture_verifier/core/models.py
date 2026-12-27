"""Normalized result model shared by all inspectors, reporters, and the CLI.

The JSON serialization of :class:`VerificationReport` follows the minimum shape
defined in the architecture ecosystem contract v1.0.0 (section 6).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum, StrEnum
from typing import Any


class Status(StrEnum):
    """Rule result statuses."""

    PASS = "PASS"
    FAIL = "FAIL"
    WARNING = "WARNING"
    NOT_VERIFIABLE = "NOT_VERIFIABLE"
    SKIPPED = "SKIPPED"


STATUS_ORDER: tuple[Status, ...] = (
    Status.PASS,
    Status.FAIL,
    Status.WARNING,
    Status.NOT_VERIFIABLE,
    Status.SKIPPED,
)


class Severity(StrEnum):
    """Rule and diagnostic severities."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class OverallStatus(StrEnum):
    """Report-level outcome."""

    PASS = "pass"
    FAIL = "fail"
    WARNING = "warning"
    ERROR = "error"


class FailOn(StrEnum):
    """Gate threshold for CLI exit code 1."""

    ERROR = "error"
    WARNING = "warning"
    NONE = "none"


class DiagnosticCode(StrEnum):
    """Diagnostic codes.

    The first block is defined by the contract. The second block contains
    verifier extensions used for configuration/source/inspector problems that
    the contract does not enumerate.
    """

    UNKNOWN_RULE = "UNKNOWN_RULE"
    INVALID_ANNOTATION = "INVALID_ANNOTATION"
    NOT_A_TEST = "NOT_A_TEST"
    DUPLICATE_ANNOTATION = "DUPLICATE_ANNOTATION"
    AMBIGUOUS_TEST = "AMBIGUOUS_TEST"
    IDENTIFICATION_CONFLICT = "IDENTIFICATION_CONFLICT"
    SCHEMA_VALIDATION_ERROR = "SCHEMA_VALIDATION_ERROR"
    UNSUPPORTED_SPEC_VERSION = "UNSUPPORTED_SPEC_VERSION"
    MODEL_VALIDATION_ERROR = "MODEL_VALIDATION_ERROR"
    PARSE_ERROR = "PARSE_ERROR"
    NO_ARCHITECTURE_PATH = "NO_ARCHITECTURE_PATH"

    # Verifier extensions (not part of the contract minimum list).
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    ARCHITECTURE_SOURCE_ERROR = "ARCHITECTURE_SOURCE_ERROR"
    INSPECTOR_UNAVAILABLE = "INSPECTOR_UNAVAILABLE"
    INSPECTOR_ERROR = "INSPECTOR_ERROR"


class ExitCode(IntEnum):
    """CLI exit codes defined by the contract."""

    SUCCESS = 0
    GATE_FAILURE = 1
    CONFIGURATION_ERROR = 2


@dataclass(frozen=True)
class Resource:
    """Location associated with a result or diagnostic.

    Paths are relative to the inspected target or architecture repository.
    """

    path: str | None = None
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.path is not None:
            data["path"] = self.path
        if self.line is not None:
            data["line"] = self.line
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Resource:
        return cls(path=data.get("path"), line=data.get("line"))


@dataclass
class Diagnostic:
    """Configuration, schema, or evidence issue kept separate from rule results."""

    code: DiagnosticCode
    severity: Severity
    message: str
    resource: Resource = field(default_factory=Resource)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": str(self.code),
            "severity": str(self.severity),
            "message": self.message,
            "resource": self.resource.to_dict(),
            "evidence": self.evidence,
        }

    def dedup_key(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False, default=str)


@dataclass
class RuleResult:
    """Result of verifying one policy rule."""

    rule_id: str
    title: str
    status: Status
    severity: Severity
    source: str
    resource: Resource = field(default_factory=Resource)
    evidence: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    recommendation: str | None = None
    # Engine-internal metadata; excluded from the serialized report.
    required: bool = field(default=True, compare=False)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "rule_id": self.rule_id,
            "title": self.title,
            "status": str(self.status),
            "severity": str(self.severity),
            "source": self.source,
            "resource": self.resource.to_dict(),
            "evidence": self.evidence,
            "message": self.message,
        }
        if self.recommendation is not None:
            data["recommendation"] = self.recommendation
        return data


@dataclass
class ArchitectureInfo:
    """Architecture repository metadata included in the report."""

    repository: str | None = None
    ref: str | None = None
    spec_version: str | None = None
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "repository": self.repository,
            "ref": self.ref,
            "spec_version": self.spec_version,
            "path": self.path,
        }


@dataclass
class TargetInfo:
    """Inspected consumer repository metadata included in the report."""

    path: str
    scope: str = "all"

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "scope": self.scope}


@dataclass
class Summary:
    """Aggregated report summary."""

    overall: OverallStatus
    counts: dict[Status, int]
    diagnostics: dict[Severity, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": str(self.overall),
            "counts": {str(status): self.counts.get(status, 0) for status in STATUS_ORDER},
            "diagnostics": {
                "error": self.diagnostics.get(Severity.ERROR, 0),
                "warning": self.diagnostics.get(Severity.WARNING, 0),
            },
        }


def compute_overall(
    results: list[RuleResult],
    diagnostics: list[Diagnostic],
) -> OverallStatus:
    """Compute the report-level outcome.

    Error-severity diagnostics are configuration/schema/source problems and
    dominate. Otherwise an error-severity FAIL or an error-severity required
    NOT_VERIFIABLE result yields ``fail``. Any remaining non-PASS finding or
    warning diagnostic yields ``warning``.
    """
    if any(d.severity == Severity.ERROR for d in diagnostics):
        return OverallStatus.ERROR
    for result in results:
        if result.severity != Severity.ERROR:
            continue
        if result.status == Status.FAIL:
            return OverallStatus.FAIL
        if result.status == Status.NOT_VERIFIABLE and result.required:
            return OverallStatus.FAIL
    if any(result.status in (Status.FAIL, Status.WARNING, Status.NOT_VERIFIABLE) for result in results):
        return OverallStatus.WARNING
    if any(d.severity == Severity.WARNING for d in diagnostics):
        return OverallStatus.WARNING
    return OverallStatus.PASS


def build_summary(results: list[RuleResult], diagnostics: list[Diagnostic]) -> Summary:
    counts: dict[Status, int] = {status: 0 for status in STATUS_ORDER}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    diag_counts: dict[Severity, int] = {Severity.ERROR: 0, Severity.WARNING: 0}
    for diagnostic in diagnostics:
        if diagnostic.severity in diag_counts:
            diag_counts[diagnostic.severity] += 1
    return Summary(overall=compute_overall(results, diagnostics), counts=counts, diagnostics=diag_counts)


def has_error_diagnostics(diagnostics: list[Diagnostic]) -> bool:
    return any(d.severity == Severity.ERROR for d in diagnostics)


def gate_failure(results: list[RuleResult], diagnostics: list[Diagnostic], fail_on: FailOn) -> bool:
    """Return True when the fail-on gate is not satisfied."""
    if has_error_diagnostics(diagnostics):
        return True
    if fail_on == FailOn.NONE:
        return False

    def is_blocking(result: RuleResult, severities: set[Severity]) -> bool:
        if result.severity not in severities:
            return False
        if result.status == Status.FAIL:
            return True
        return result.status == Status.NOT_VERIFIABLE and result.required

    if fail_on == FailOn.ERROR:
        return any(is_blocking(result, {Severity.ERROR}) for result in results)
    # FailOn.WARNING: also WARNING results and warning-severity findings.
    return any(
        result.status == Status.WARNING or is_blocking(result, {Severity.ERROR, Severity.WARNING})
        for result in results
    )


def compute_exit_code(results: list[RuleResult], diagnostics: list[Diagnostic], fail_on: FailOn) -> ExitCode:
    if has_error_diagnostics(diagnostics):
        return ExitCode.CONFIGURATION_ERROR
    if gate_failure(results, diagnostics, fail_on):
        return ExitCode.GATE_FAILURE
    return ExitCode.SUCCESS


@dataclass
class VerificationReport:
    """Complete verification report."""

    architecture: ArchitectureInfo
    target: TargetInfo
    results: list[RuleResult] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    schema_version: str = "1.0"
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
    fail_on: FailOn = field(default=FailOn.ERROR, repr=False)

    @property
    def summary(self) -> Summary:
        return build_summary(self.results, self.diagnostics)

    @property
    def exit_code(self) -> ExitCode:
        return compute_exit_code(self.results, self.diagnostics, self.fail_on)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generated_at": self.generated_at,
            "architecture": self.architecture.to_dict(),
            "target": self.target.to_dict(),
            "summary": self.summary.to_dict(),
            "results": [result.to_dict() for result in self.results],
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
        }
