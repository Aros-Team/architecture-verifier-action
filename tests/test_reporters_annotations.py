from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from architecture_verifier.core.models import (
    ArchitectureInfo,
    Diagnostic,
    DiagnosticCode,
    FailOn,
    Resource,
    RuleResult,
    Severity,
    Status,
    TargetInfo,
    VerificationReport,
)
from architecture_verifier.reporters.github_annotations import (
    escape_message,
    escape_property,
    render_github_annotations,
)
from architecture_verifier.reporters import write_reports
from tests.helpers import REPORT_SCHEMA


def make_result(
    rule_id: str,
    status: Status,
    *,
    severity: Severity = Severity.ERROR,
    required: bool = True,
    message: str = "message",
    path: str | None = "src/orders/service.py",
    line: int | None = 7,
    title: str = "Rule title",
) -> RuleResult:
    return RuleResult(
        rule_id=rule_id,
        title=title,
        status=status,
        severity=severity,
        source="test-source",
        resource=Resource(path=path, line=line),
        evidence={"k": "v"},
        message=message,
        recommendation="recommendation" if status == Status.FAIL else None,
        required=required,
    )


def make_report(results: list[RuleResult], diagnostics: list[Diagnostic] | None = None) -> VerificationReport:
    return VerificationReport(
        architecture=ArchitectureInfo(repository="owner/arch", ref="v1.0.0", spec_version="1.0.0", path="/arch"),
        target=TargetInfo(path="/workspace", scope="all"),
        results=results,
        diagnostics=diagnostics or [],
        fail_on=FailOn.ERROR,
    )


def test_escape_helpers_follow_github_workflow_command_rules() -> None:
    assert escape_message("100% done\r\nline2") == "100%25 done%0D%0Aline2"
    assert escape_property("a,b:c%") == "a%2Cb%3Ac%25"


def test_render_github_annotations_maps_statuses_and_diagnostics() -> None:
    results = [
        make_result("RULE-PASS-001", Status.PASS),
        make_result("RULE-SKIP-001", Status.SKIPPED, required=False),
        make_result("RULE-NV-OPT-001", Status.NOT_VERIFIABLE, required=False),
        make_result("RULE-NV-REQ-001", Status.NOT_VERIFIABLE, message="evidence missing"),
        make_result("RULE-FAIL-ERR-001", Status.FAIL, severity=Severity.ERROR, message="bad 100%\nnext"),
        make_result("RULE-FAIL-WARN-001", Status.FAIL, severity=Severity.WARNING, path="src/billing/invoices.py"),
        make_result("RULE-FAIL-INFO-001", Status.FAIL, severity=Severity.INFO),
        make_result("RULE-WARNING-001", Status.WARNING, severity=Severity.WARNING, title="Warn: title, x"),
    ]
    diagnostics = [
        Diagnostic(
            code=DiagnosticCode.PARSE_ERROR,
            severity=Severity.ERROR,
            message="parse failed % here",
            resource=Resource(path="src/broken.py", line=3),
        ),
        Diagnostic(
            code=DiagnosticCode.UNKNOWN_RULE,
            severity=Severity.WARNING,
            message="unknown rule",
            resource=Resource(path="tests/test_x.py", line=1),
        ),
        Diagnostic(
            code=DiagnosticCode.INSPECTOR_UNAVAILABLE,
            severity=Severity.INFO,
            message="info ignored",
        ),
    ]
    lines = render_github_annotations(make_report(results, diagnostics))
    joined = "\n".join(lines)
    assert "RULE-PASS-001" not in joined
    assert "RULE-SKIP-001" not in joined
    assert "RULE-NV-OPT-001" not in joined
    assert len(lines) == 7

    fail_error = next(line for line in lines if "RULE-FAIL-ERR-001" in line)
    assert fail_error.startswith(
        "::error file=src/orders/service.py,line=7,title=RULE-FAIL-ERR-001%3A Rule title::"
    )
    assert "bad 100%25%0Anext" in fail_error
    assert "::warning " in next(line for line in lines if "RULE-FAIL-WARN-001" in line)
    assert "::notice " in next(line for line in lines if "RULE-FAIL-INFO-001" in line)
    assert "::warning " in next(line for line in lines if "RULE-NV-REQ-001" in line)
    assert "::warning " in next(line for line in lines if "RULE-WARNING-001" in line)
    assert "title=RULE-WARNING-001%3A Warn%3A title%2C x" in next(
        line for line in lines if "RULE-WARNING-001" in line
    )
    diag_error = next(line for line in lines if "Architecture verifier diagnostic%3A PARSE_ERROR" in line)
    assert diag_error.startswith("::error file=src/broken.py,line=3,title=")
    assert "parse failed %25 here" in diag_error
    assert "UNKNOWN_RULE" in joined
    assert "info ignored" not in joined


def test_render_annotations_relative_paths_and_no_file(tmp_path: Path) -> None:
    target = tmp_path / "workspace"
    target.mkdir()
    absolute = target / "src" / "deep" / "file.py"
    results = [
        make_result(
            "RULE-001",
            Status.FAIL,
            path=str(absolute),
            line=None,
            message="absolute path result",
        ),
        make_result("RULE-002", Status.FAIL, path=None, line=None, message="no file result"),
    ]
    lines = render_github_annotations(make_report(results), target_root=target)
    assert lines[0].startswith("::error file=src/deep/file.py,title=RULE-001%3A Rule title::")
    assert ",line=" not in lines[0]
    assert "::error title=RULE-002%3A Rule title::no file result" == lines[1]


def test_json_markdown_reporters_and_schema(tmp_path: Path) -> None:
    results = [
        make_result("RULE-001", Status.FAIL, message="dependency violation | with pipe"),
        make_result("RULE-002", Status.PASS, title="Passing rule"),
    ]
    report = make_report(results)
    written = write_reports(report, tmp_path / "out", "both")
    assert set(written) == {"json", "markdown"}
    assert written["json"] == tmp_path / "out" / "report.json"
    assert written["markdown"] == tmp_path / "out" / "report.md"

    data = json.loads(written["json"].read_text(encoding="utf-8"))
    schema = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(data)
    assert data["generated_at"].endswith("Z")
    assert data["architecture"]["repository"] == "owner/arch"
    assert data["summary"]["counts"]["FAIL"] == 1
    assert data["summary"]["counts"]["PASS"] == 1
    assert data["results"][0]["recommendation"] == "recommendation"
    assert "recommendation" not in data["results"][1]

    markdown = written["markdown"].read_text(encoding="utf-8")
    assert "# Architecture Verification Report" in markdown
    assert "| RULE-001 | Rule title | FAIL | error | test-source |" in markdown
    assert "dependency violation \\| with pipe" in markdown
    assert "### FAIL — RULE-001: Rule title" in markdown
    assert "- Recommendation: recommendation" in markdown
    assert '"k": "v"' in markdown
    assert "_No diagnostics._" in markdown


def test_write_reports_single_formats(tmp_path: Path) -> None:
    report = make_report([make_result("RULE-001", Status.PASS)])
    json_written = write_reports(report, tmp_path / "json", "json")
    assert set(json_written) == {"json"}
    md_written = write_reports(report, tmp_path / "md", "markdown")
    assert set(md_written) == {"markdown"}
