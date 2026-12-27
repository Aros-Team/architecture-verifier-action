from __future__ import annotations

import json

from architecture_verifier.core.models import (
    ArchitectureInfo,
    Diagnostic,
    DiagnosticCode,
    ExitCode,
    FailOn,
    Resource,
    RuleResult,
    Severity,
    Status,
    TargetInfo,
    VerificationReport,
    compute_exit_code,
    compute_overall,
    gate_failure,
)


def make_result(
    status: Status,
    *,
    severity: Severity = Severity.ERROR,
    required: bool = True,
    rule_id: str = "EXAMPLE-ARCH-001",
    recommendation: str | None = None,
) -> RuleResult:
    return RuleResult(
        rule_id=rule_id,
        title="Example rule",
        status=status,
        severity=severity,
        source="module-dependencies",
        resource=Resource(path="src/a.py", line=3),
        evidence={"import": "x"},
        message="example message",
        recommendation=recommendation,
        required=required,
    )


def make_diagnostic(severity: Severity = Severity.ERROR, code: DiagnosticCode = DiagnosticCode.SCHEMA_VALIDATION_ERROR) -> Diagnostic:
    return Diagnostic(code=code, severity=severity, message="example diagnostic", resource=Resource(path="model/x.yaml"))


def test_overall_and_exit_codes_for_results() -> None:
    passing = make_result(Status.PASS)
    assert compute_overall([passing], []) == "pass"
    assert compute_exit_code([passing], [], FailOn.ERROR) == ExitCode.SUCCESS

    failing = make_result(Status.FAIL)
    assert compute_overall([failing], []) == "fail"
    assert gate_failure([failing], [], FailOn.ERROR)
    assert compute_exit_code([failing], [], FailOn.ERROR) == ExitCode.GATE_FAILURE
    assert compute_exit_code([failing], [], FailOn.NONE) == ExitCode.SUCCESS

    warning_fail = make_result(Status.FAIL, severity=Severity.WARNING)
    assert compute_overall([warning_fail], []) == "warning"
    assert not gate_failure([warning_fail], [], FailOn.ERROR)
    assert gate_failure([warning_fail], [], FailOn.WARNING)
    assert compute_exit_code([warning_fail], [], FailOn.ERROR) == ExitCode.SUCCESS
    assert compute_exit_code([warning_fail], [], FailOn.WARNING) == ExitCode.GATE_FAILURE

    warning_status = make_result(Status.WARNING, severity=Severity.WARNING)
    assert compute_overall([warning_status], []) == "warning"
    assert not gate_failure([warning_status], [], FailOn.ERROR)
    assert gate_failure([warning_status], [], FailOn.WARNING)


def test_required_not_verifiable_gates_only_when_required() -> None:
    required_nv = make_result(Status.NOT_VERIFIABLE, required=True)
    assert compute_overall([required_nv], []) == "fail"
    assert gate_failure([required_nv], [], FailOn.ERROR)
    assert compute_exit_code([required_nv], [], FailOn.ERROR) == ExitCode.GATE_FAILURE
    assert compute_exit_code([required_nv], [], FailOn.NONE) == ExitCode.SUCCESS

    optional_nv = make_result(Status.NOT_VERIFIABLE, required=False)
    assert compute_overall([optional_nv], []) == "warning"
    assert not gate_failure([optional_nv], [], FailOn.ERROR)
    assert not gate_failure([optional_nv], [], FailOn.WARNING)

    optional_skipped = make_result(Status.SKIPPED, required=False)
    assert compute_overall([optional_skipped], []) == "pass"
    assert compute_exit_code([optional_skipped], [], FailOn.ERROR) == ExitCode.SUCCESS


def test_warning_severity_required_not_verifiable_gates_at_warning_only() -> None:
    nv = make_result(Status.NOT_VERIFIABLE, severity=Severity.WARNING, required=True)
    assert compute_overall([nv], []) == "warning"
    assert not gate_failure([nv], [], FailOn.ERROR)
    assert gate_failure([nv], [], FailOn.WARNING)


def test_error_diagnostics_dominate() -> None:
    passing = make_result(Status.PASS)
    error_diag = make_diagnostic(Severity.ERROR)
    assert compute_overall([passing], [error_diag]) == "error"
    assert gate_failure([passing], [error_diag], FailOn.NONE)
    assert compute_exit_code([passing], [error_diag], FailOn.NONE) == ExitCode.CONFIGURATION_ERROR
    assert compute_exit_code([passing], [error_diag], FailOn.ERROR) == ExitCode.CONFIGURATION_ERROR

    warning_diag = make_diagnostic(Severity.WARNING, DiagnosticCode.PARSE_ERROR)
    assert compute_overall([passing], [warning_diag]) == "warning"
    assert not gate_failure([passing], [warning_diag], FailOn.ERROR)
    assert compute_exit_code([passing], [warning_diag], FailOn.ERROR) == ExitCode.SUCCESS


def test_report_to_dict_matches_contract_shape() -> None:
    result = make_result(Status.FAIL, recommendation="fix it")
    diagnostic = make_diagnostic(Severity.WARNING, DiagnosticCode.INSPECTOR_UNAVAILABLE)
    report = VerificationReport(
        architecture=ArchitectureInfo(repository="owner/repo", ref="v1.0.0", spec_version="1.0.0", path="/tmp/arch"),
        target=TargetInfo(path=".", scope="backend"),
        results=[result, make_result(Status.PASS, rule_id="EXAMPLE-ARCH-002")],
        diagnostics=[diagnostic],
        generated_at="2026-01-01T00:00:00Z",
    )
    data = report.to_dict()
    assert set(data) == {
        "schema_version",
        "generated_at",
        "architecture",
        "target",
        "summary",
        "results",
        "diagnostics",
    }
    assert data["schema_version"] == "1.0"
    assert data["generated_at"] == "2026-01-01T00:00:00Z"
    assert data["architecture"] == {
        "repository": "owner/repo",
        "ref": "v1.0.0",
        "spec_version": "1.0.0",
        "path": "/tmp/arch",
    }
    assert data["target"] == {"path": ".", "scope": "backend"}
    assert data["summary"] == {
        "overall": "fail",
        "counts": {"PASS": 1, "FAIL": 1, "WARNING": 0, "NOT_VERIFIABLE": 0, "SKIPPED": 0},
        "diagnostics": {"error": 0, "warning": 1},
    }
    first = data["results"][0]
    assert set(first) == {
        "rule_id",
        "title",
        "status",
        "severity",
        "source",
        "resource",
        "evidence",
        "message",
        "recommendation",
    }
    assert first["resource"] == {"path": "src/a.py", "line": 3}
    assert first["status"] == "FAIL"
    assert first["severity"] == "error"
    second = data["results"][1]
    assert "recommendation" not in second
    assert data["diagnostics"][0]["code"] == "INSPECTOR_UNAVAILABLE"
    assert data["diagnostics"][0]["severity"] == "warning"
    # JSON serializable and internal metadata is not leaked.
    serialized = json.dumps(data)
    assert "required" not in serialized
    assert "fail_on" not in serialized


def test_empty_resource_serializes_to_empty_object() -> None:
    assert Resource().to_dict() == {}
    assert Resource(path="a.py").to_dict() == {"path": "a.py"}
    assert Resource(path="a.py", line=2).to_dict() == {"path": "a.py", "line": 2}
