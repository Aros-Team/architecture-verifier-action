"""Command-line interface for the architecture verifier.

Exit codes (contract section 6):
* ``0`` success
* ``1`` gate failure according to ``--fail-on``
* ``2`` configuration / schema / diagnostic error

``execute_verify`` is shared with the GitHub Action entrypoint so the local CLI
and the Action run the exact same engine and report-writing path.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from architecture_verifier import __version__
from architecture_verifier.core.config import VerifierConfig, load_config
from architecture_verifier.core.engine import VerificationEngine
from architecture_verifier.core.models import (
    ArchitectureInfo,
    Diagnostic,
    DiagnosticCode,
    ExitCode,
    FailOn,
    Resource,
    Severity,
    Status,
    TargetInfo,
    VerificationReport,
)
from architecture_verifier.errors import VerifierError
from architecture_verifier.git_source import ArchitectureSource, open_architecture_source, open_local_architecture
from architecture_verifier.model.architecture import ArchitectureModel
from architecture_verifier.parser.architecture_loader import load_architecture
from architecture_verifier.reporters import REPORT_FORMAT_CHOICES, write_reports
from architecture_verifier.test_reports.parsers import TEST_FRAMEWORK_CHOICES


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="architecture-verifier",
        description="Verify consumer code against an architecture-as-code repository.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify = subparsers.add_parser(
        "verify",
        help="Verify a consumer target against an architecture repository",
    )
    verify.add_argument(
        "--architecture",
        metavar="PATH",
        default=None,
        help="Local architecture repository directory (or its architecture.yaml)",
    )
    verify.add_argument(
        "--architecture-repository",
        metavar="OWNER/REPO",
        default=None,
        help="GitHub architecture repository to download as a tarball (alternative to --architecture)",
    )
    verify.add_argument(
        "--architecture-ref",
        metavar="REF",
        default="main",
        help="Git ref for --architecture-repository (default: main)",
    )
    verify.add_argument(
        "--token",
        metavar="TOKEN",
        default=None,
        help="Token for reading a private architecture repository (defaults to $GITHUB_TOKEN)",
    )
    verify.add_argument("--target", metavar="PATH", default=".", help="Target repository to inspect (default: .)")
    verify.add_argument(
        "--scope",
        default="all",
        help="Scope label; optionally mapped to path filters via --config (default: all)",
    )
    verify.add_argument("--config", metavar="PATH", default=None, help="Consumer config YAML file")
    verify.add_argument(
        "--fail-on",
        choices=[value.value for value in FailOn],
        default=FailOn.ERROR.value,
        help="Gate threshold: error (default), warning, or none",
    )
    verify.add_argument(
        "--report-format",
        choices=list(REPORT_FORMAT_CHOICES),
        default="both",
        help="Report format(s) to write: both (default), json, or markdown",
    )
    verify.add_argument(
        "--report-dir",
        metavar="DIR",
        default="architecture-report",
        help="Directory for report.json / report.md (default: architecture-report)",
    )
    verify.add_argument(
        "--test-report",
        metavar="PATH",
        action="append",
        default=[],
        help=(
            "Test report path or glob (repeatable; entries may also be comma/newline separated). "
            "Supports pytest/JUnit XML and Jest/Vitest JSON."
        ),
    )
    verify.add_argument(
        "--test-framework",
        choices=list(TEST_FRAMEWORK_CHOICES),
        default="auto",
        help="Test report framework: auto (default), pytest, jest, vitest, or junit",
    )

    validate = subparsers.add_parser(
        "validate",
        help="Validate an architecture repository (manifest, schemas, semantics) without inspecting code",
    )
    validate.add_argument("--architecture", metavar="PATH", required=True, help="Local architecture repository path")
    return parser


def _dedup_diagnostics(diagnostics: Sequence[Diagnostic]) -> list[Diagnostic]:
    result: list[Diagnostic] = []
    seen: set[str] = set()
    for diagnostic in diagnostics:
        key = diagnostic.dedup_key()
        if key not in seen:
            seen.add(key)
            result.append(diagnostic)
    return result


def _write_reports(report: VerificationReport, report_dir: str, report_format: str) -> dict[str, Path]:
    try:
        return write_reports(report, report_dir, report_format)
    except OSError as exc:
        print(f"error: failed to write reports to {report_dir}: {exc}", file=sys.stderr)
        return {}


def print_summary(report: VerificationReport, written: dict[str, Path]) -> None:
    summary = report.summary
    architecture = report.architecture
    print(f"Architecture verification: {str(summary.overall).upper()}")
    if architecture.repository:
        arch_label = f"{architecture.repository}@{architecture.ref}" if architecture.ref else architecture.repository
    else:
        arch_label = architecture.path or "(unknown)"
    spec = f" (spec {architecture.spec_version})" if architecture.spec_version else ""
    print(f"  Architecture: {arch_label}{spec}")
    print(f"  Target: {report.target.path} (scope: {report.target.scope})")
    total = len(report.results)
    counts = ", ".join(f"{status} {summary.counts.get(status, 0)}" for status in Status)
    print(f"  Results: {total} total — {counts}")
    errors = summary.diagnostics.get(Severity.ERROR, 0)
    warnings = summary.diagnostics.get(Severity.WARNING, 0)
    print(f"  Diagnostics: {errors} error(s), {warnings} warning(s)")
    for result in report.results:
        line = f"  [{result.status}] {result.rule_id}: {result.title}"
        if result.message:
            line += f" — {result.message}"
        print(line)
    for diagnostic in report.diagnostics:
        location = ""
        if diagnostic.resource.path:
            location = f" ({diagnostic.resource.path}"
            if diagnostic.resource.line is not None:
                location += f":{diagnostic.resource.line}"
            location += ")"
        print(f"  [diag:{diagnostic.severity}] {diagnostic.code}: {diagnostic.message}{location}")
    if written:
        print("  Reports: " + ", ".join(str(path) for path in written.values()))
    print(f"  Exit code: {int(report.exit_code)}")


def _error_report(
    *,
    diagnostics: Sequence[Diagnostic],
    architecture_info: ArchitectureInfo,
    target: str,
    scope: str,
    fail_on: FailOn,
) -> VerificationReport:
    return VerificationReport(
        architecture=architecture_info,
        target=TargetInfo(path=target, scope=scope),
        results=[],
        diagnostics=_dedup_diagnostics(diagnostics),
        fail_on=fail_on,
    )


def execute_verify(args: Any) -> tuple[VerificationReport, dict[str, Path], int]:
    """Run verification described by an argparse-like namespace.

    Returns ``(report, written_reports, exit_code)`` and does not print the
    summary, so both the CLI and the Action entrypoint can reuse it.
    """
    fail_on_values = {value.value for value in FailOn}
    setup_diagnostics: list[Diagnostic] = []
    if args.fail_on not in fail_on_values:
        setup_diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.CONFIGURATION_ERROR,
                severity=Severity.ERROR,
                message=(
                    f"Unsupported fail-on value '{args.fail_on}'; expected one of: "
                    + ", ".join(sorted(fail_on_values))
                ),
                evidence={"fail_on": args.fail_on},
            )
        )
    fail_on = FailOn(args.fail_on) if args.fail_on in fail_on_values else FailOn.ERROR
    report_format = args.report_format if args.report_format in REPORT_FORMAT_CHOICES else "both"
    if args.report_format not in REPORT_FORMAT_CHOICES:
        setup_diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.CONFIGURATION_ERROR,
                severity=Severity.ERROR,
                message=(
                    f"Unsupported report-format value '{args.report_format}'; expected one of: "
                    + ", ".join(REPORT_FORMAT_CHOICES)
                ),
                resource=Resource(),
                evidence={"report_format": args.report_format},
            )
        )
    source: ArchitectureSource | None = None
    spec_version: str | None = None
    token: str | None = args.token
    if token is None and args.architecture_repository is not None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    api_base_url: str | None = getattr(args, "api_base_url", None)

    def architecture_info() -> ArchitectureInfo:
        return ArchitectureInfo(
            repository=source.repository if source is not None else args.architecture_repository,
            ref=source.ref if source is not None else (args.architecture_ref if args.architecture_repository else None),
            spec_version=spec_version,
            path=str(source.root) if source is not None else args.architecture,
        )

    def fail_with(exc: VerifierError) -> tuple[VerificationReport, dict[str, Path], int]:
        report = _error_report(
            diagnostics=exc.diagnostics,
            architecture_info=architecture_info(),
            target=args.target,
            scope=args.scope,
            fail_on=fail_on,
        )
        written = _write_reports(report, args.report_dir, report_format)
        return report, written, int(ExitCode.CONFIGURATION_ERROR)

    if setup_diagnostics:
        report = _error_report(
            diagnostics=setup_diagnostics,
            architecture_info=architecture_info(),
            target=args.target,
            scope=args.scope,
            fail_on=fail_on,
        )
        written = _write_reports(report, args.report_dir, report_format)
        return report, written, int(ExitCode.CONFIGURATION_ERROR)

    try:
        try:
            if api_base_url:
                source = open_architecture_source(
                    architecture_path=args.architecture,
                    repository=args.architecture_repository,
                    ref=args.architecture_ref,
                    token=token,
                    api_base_url=api_base_url,
                )
            else:
                source = open_architecture_source(
                    architecture_path=args.architecture,
                    repository=args.architecture_repository,
                    ref=args.architecture_ref,
                    token=token,
                )
            model: ArchitectureModel = load_architecture(source.root)
            spec_version = model.spec_version
            config: VerifierConfig = load_config(args.config)
        except VerifierError as exc:
            return fail_with(exc)

        engine = VerificationEngine(
            model,
            config=config,
            test_reports=list(args.test_report),
            test_framework=args.test_framework,
        )
        try:
            report = engine.verify(
                args.target,
                scope=args.scope,
                repository=source.repository,
                ref=source.ref,
                architecture_path=str(source.root),
                fail_on=fail_on,
            )
        except VerifierError as exc:
            return fail_with(exc)

        written = _write_reports(report, args.report_dir, report_format)
        if not written:
            return report, written, int(ExitCode.CONFIGURATION_ERROR)
        return report, written, int(report.exit_code)
    finally:
        if source is not None:
            source.close()


def run_verify(args: argparse.Namespace) -> int:
    report, written, code = execute_verify(args)
    print_summary(report, written)
    return code


def run_validate(args: argparse.Namespace) -> int:
    try:
        source = open_local_architecture(args.architecture)
    except VerifierError as exc:
        for diagnostic in exc.diagnostics:
            print(f"[{diagnostic.severity}] {diagnostic.code}: {diagnostic.message}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    try:
        try:
            model = load_architecture(source.root)
        except VerifierError as exc:
            for diagnostic in exc.diagnostics:
                location = ""
                if diagnostic.resource.path:
                    location = f" ({diagnostic.resource.path}"
                    if diagnostic.resource.line is not None:
                        location += f":{diagnostic.resource.line}"
                    location += ")"
                print(f"[{diagnostic.severity}] {diagnostic.code}: {diagnostic.message}{location}", file=sys.stderr)
            return int(ExitCode.CONFIGURATION_ERROR)
    finally:
        source.close()
    print(
        f"Architecture is valid: spec_version {model.spec_version}, "
        f"{len(model.modules)} module(s), {len(model.layers)} layer(s), "
        f"{len(model.interfaces)} interface(s), {len(model.policies)} policy rule(s)."
    )
    return int(ExitCode.SUCCESS)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args: Any = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "verify":
        return run_verify(args)
    if args.command == "validate":
        return run_validate(args)
    parser.print_help()
    return int(ExitCode.CONFIGURATION_ERROR)


if __name__ == "__main__":
    raise SystemExit(main())
