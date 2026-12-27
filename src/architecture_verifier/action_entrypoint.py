"""GitHub Action (Docker) entrypoint.

Reads GitHub Action ``INPUT_*`` environment variables, builds the same
verification arguments as the CLI, and calls :func:`execute_verify` from
:mod:`architecture_verifier.cli` so the Action and local CLI share one engine
and report path. Writes step outputs, a job summary and workflow-command
annotations, then exits with the engine exit code (0/1/2).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from architecture_verifier import __version__
from architecture_verifier.cli import execute_verify, print_summary
from architecture_verifier.core.models import Severity, Status, VerificationReport
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.reporters.github_annotations import render_github_annotations
from architecture_verifier.reporters.markdown_reporter import MarkdownReporter


def read_input(name: str) -> str | None:
    """Read an Action input from env (hyphen -> underscore preferred)."""
    upper = name.upper()
    candidates = [f"INPUT_{upper.replace('-', '_')}", f"INPUT_{upper}"]
    for key in candidates:
        if key in os.environ:
            value = os.environ[key].strip()
            if value:
                return value
    return None


def _relative_output_path(path: Path, workspace: Path) -> str:
    try:
        return normalize_rel_path(path.resolve(strict=False).relative_to(workspace.resolve()).as_posix())
    except (OSError, ValueError):
        return str(path)


def _append_to_env_file(env_name: str, content: str) -> None:
    target = os.environ.get(env_name)
    if not target:
        return
    try:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(content)
    except OSError as exc:
        print(f"warning: failed to write {env_name} ({target}): {exc}", file=sys.stderr)


def _result_counts(report: VerificationReport) -> tuple[int, int]:
    summary = report.summary
    errors = summary.diagnostics.get(Severity.ERROR, 0)
    warnings = summary.diagnostics.get(Severity.WARNING, 0)
    for result in report.results:
        if result.status == Status.FAIL:
            if result.severity == Severity.ERROR:
                errors += 1
            else:
                warnings += 1
        elif result.status == Status.WARNING:
            warnings += 1
    return errors, warnings


def _result_word(exit_code: int) -> str:
    if exit_code == 0:
        return "pass"
    if exit_code == 1:
        return "fail"
    return "error"


def main(argv: Sequence[str] | None = None) -> int:
    # ``argv`` is accepted for testability; the Action itself passes none.
    del argv
    workspace = Path(os.environ.get("GITHUB_WORKSPACE") or os.getcwd()).resolve()
    architecture_repository = read_input("architecture-repository")
    architecture_ref = read_input("architecture-ref") or "main"
    token = read_input("token")
    scope = read_input("scope") or "all"
    config_file = read_input("config-file")
    test_reports_raw = read_input("test-reports") or ""
    test_report_alias = read_input("test-report") or ""
    test_framework = read_input("test-framework") or "auto"
    fail_on = read_input("fail-on") or "error"
    report_format = read_input("report-format") or "both"
    report_dir_raw = read_input("report-dir") or "architecture-report"

    config_path: str | None = None
    if config_file:
        candidate = Path(config_file)
        config_path = str(candidate if candidate.is_absolute() else workspace / candidate)
    report_dir = Path(report_dir_raw)
    if not report_dir.is_absolute():
        report_dir = workspace / report_dir

    raw_reports: list[str] = []
    if test_reports_raw:
        raw_reports.append(test_reports_raw)
    if test_report_alias:
        raw_reports.append(test_report_alias)

    api_base_url = os.environ.get("ARCHITECTURE_VERIFIER_API_BASE_URL") or os.environ.get("GITHUB_API_URL") or None
    args = argparse.Namespace(
        command="verify",
        architecture=None,
        architecture_repository=architecture_repository,
        architecture_ref=architecture_ref,
        token=token,
        target=str(workspace),
        scope=scope,
        config=config_path,
        fail_on=fail_on,
        report_format=report_format,
        report_dir=str(report_dir),
        test_report=raw_reports,
        test_framework=test_framework,
        api_base_url=api_base_url,
    )

    report, written, code = execute_verify(args)
    print(f"architecture-verifier-action {__version__}")
    print_summary(report, written)
    annotations = render_github_annotations(report, target_root=workspace)
    for line in annotations:
        print(line)

    report_json = _relative_output_path(written["json"], workspace) if "json" in written else ""
    report_markdown = _relative_output_path(written["markdown"], workspace) if "markdown" in written else ""
    report_path = report_markdown or report_json
    errors, warnings = _result_counts(report)
    outputs = {
        "result": _result_word(code),
        "errors": str(errors),
        "warnings": str(warnings),
        "report-path": report_path,
        "report-json": report_json,
        "report-markdown": report_markdown,
    }
    output_lines = "".join(f"{key}={value}\n" for key, value in outputs.items())
    _append_to_env_file("GITHUB_OUTPUT", output_lines)

    if "markdown" in written:
        try:
            markdown = Path(written["markdown"]).read_text(encoding="utf-8")
        except OSError:
            markdown = MarkdownReporter().render(report)
    else:
        markdown = MarkdownReporter().render(report)
    if not markdown.endswith("\n"):
        markdown += "\n"
    _append_to_env_file("GITHUB_STEP_SUMMARY", markdown)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
