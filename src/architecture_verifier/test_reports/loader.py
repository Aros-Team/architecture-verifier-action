"""Expand and load test report inputs into normalized executions."""

from __future__ import annotations

import glob
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.test_reports.models import TestExecution
from architecture_verifier.test_reports.parsers import (
    TEST_FRAMEWORK_CHOICES,
    TestReportParseError,
    parse_test_report_text,
)

_GLOB_CHARS = re.compile(r"[*?\[]")


@dataclass
class LoadedTestReports:
    """All normalized executions and load diagnostics for a verification run."""

    executions: tuple[TestExecution, ...] = ()
    diagnostics: list[Diagnostic] = field(default_factory=list)
    files: tuple[str, ...] = ()
    frameworks: tuple[str, ...] = ()

    @property
    def has_errors(self) -> bool:
        return any(diagnostic.severity == Severity.ERROR for diagnostic in self.diagnostics)


def split_report_entries(raw: str) -> list[str]:
    """Split a report input on newlines and commas, trimming whitespace."""
    entries: list[str] = []
    for line in raw.replace("\r", "\n").split("\n"):
        for part in line.split(","):
            entry = part.strip()
            if entry:
                entries.append(entry)
    return entries


def _display_path(path: Path, target_root: Path) -> str:
    try:
        return normalize_rel_path(path.resolve(strict=False).relative_to(target_root.resolve()).as_posix())
    except (OSError, ValueError):
        return str(path)


def _error(message: str, *, resource_path: str | None = None, code: DiagnosticCode = DiagnosticCode.PARSE_ERROR, **evidence: object) -> Diagnostic:
    return Diagnostic(
        code=code,
        severity=Severity.ERROR,
        message=message,
        resource=Resource(path=resource_path),
        evidence=dict(evidence),
    )


def _expand_reports(
    raw_reports: Sequence[Path | str], target_root: Path
) -> tuple[list[Path], list[Diagnostic]]:
    resolved_files: list[Path] = []
    seen: set[Path] = set()
    diagnostics: list[Diagnostic] = []

    for raw in raw_reports:
        for entry in split_report_entries(str(raw)):
            matched: list[Path] = []
            if _GLOB_CHARS.search(entry):
                pattern_path = Path(entry)
                patterns = (
                    [str(pattern_path)]
                    if pattern_path.is_absolute()
                    else [entry, str(target_root / entry)]
                )
                for pattern in patterns:
                    hits = sorted(Path(hit) for hit in glob.glob(pattern, recursive=True))
                    matched = [hit for hit in hits if hit.is_file()]
                    if matched:
                        break
                if not matched:
                    diagnostics.append(
                        _error(
                            f"Test report pattern matched no files: '{entry}'",
                            resource_path=entry,
                            pattern=entry,
                        )
                    )
                    continue
            else:
                candidate = Path(entry)
                if candidate.is_absolute():
                    if not candidate.exists():
                        diagnostics.append(
                            _error(
                                f"Test report file not found: '{entry}'",
                                resource_path=entry,
                                path=entry,
                            )
                        )
                        continue
                    if candidate.is_dir():
                        diagnostics.append(
                            _error(
                                f"Test report path is a directory, expected a file: '{entry}'",
                                resource_path=entry,
                                path=entry,
                            )
                        )
                        continue
                    matched = [candidate]
                else:
                    candidates = [Path.cwd() / candidate, target_root / candidate]
                    existing = next((item for item in candidates if item.exists()), None)
                    if existing is None:
                        diagnostics.append(
                            _error(
                                f"Test report file not found: '{entry}'",
                                resource_path=entry,
                                path=entry,
                            )
                        )
                        continue
                    if existing.is_dir():
                        diagnostics.append(
                            _error(
                                f"Test report path is a directory, expected a file: '{entry}'",
                                resource_path=entry,
                                path=entry,
                            )
                        )
                        continue
                    matched = [existing]
            for hit in matched:
                key = hit.resolve(strict=False)
                if key not in seen:
                    seen.add(key)
                    resolved_files.append(hit)
    return resolved_files, diagnostics


def _normalize_execution_file(raw: str | None, target_root: Path) -> str | None:
    if not raw:
        return None
    value = raw.strip().replace("\\", "/")
    if not value:
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        root_resolved = target_root.resolve()
        try:
            return normalize_rel_path(candidate.resolve(strict=False).relative_to(root_resolved).as_posix())
        except (OSError, ValueError):
            pass
        # Reports produced in another job/checkout may carry absolute paths
        # from that machine (for example /home/runner/work/app/app/tests/x).
        # Map them only when a suffix of the reported path exists as a real
        # file inside the target; never guess otherwise.
        parts = [part for part in candidate.parts if part not in ("/", "\\", ".")]
        for start in range(1, len(parts)):
            suffix = "/".join(parts[start:])
            if not suffix or ".." in parts[start:]:
                continue
            try:
                resolved_suffix = (target_root / suffix).resolve(strict=False)
            except OSError:
                continue
            if resolved_suffix != root_resolved and root_resolved not in resolved_suffix.parents:
                continue
            if resolved_suffix.is_file():
                return normalize_rel_path(suffix)
        return normalize_rel_path(value)
    return normalize_rel_path(value)


def load_test_reports(
    raw_reports: Sequence[Path | str],
    *,
    framework: str = "auto",
    target_root: Path,
) -> LoadedTestReports:
    """Expand report paths/globs, parse every report and normalize paths."""
    loaded = LoadedTestReports()
    if framework not in TEST_FRAMEWORK_CHOICES:
        loaded.diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.CONFIGURATION_ERROR,
                severity=Severity.ERROR,
                message=(
                    f"Unsupported test framework '{framework}'; expected one of: "
                    + ", ".join(TEST_FRAMEWORK_CHOICES)
                ),
                evidence={"test_framework": framework},
            )
        )
        return loaded

    files, diagnostics = _expand_reports(raw_reports, target_root)
    executions: list[TestExecution] = []
    frameworks: set[str] = set()
    display_files: list[str] = []

    for path in files:
        display = _display_path(path, target_root)
        display_files.append(display)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            diagnostics.append(
                _error(
                    f"Failed to read test report '{display}': {exc}",
                    resource_path=display,
                    report=display,
                )
            )
            continue
        try:
            parsed = parse_test_report_text(text, framework, filename=path.name)
        except TestReportParseError as exc:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.PARSE_ERROR,
                    severity=Severity.ERROR,
                    message=f"Failed to parse test report '{display}': {exc.message}",
                    resource=Resource(path=display, line=exc.line),
                    evidence={"report": display, "framework": framework},
                )
            )
            continue
        for execution in parsed:
            normalized_file = _normalize_execution_file(execution.file_path, target_root)
            normalized = TestExecution(
                framework=execution.framework,
                name=execution.name,
                status=execution.status,
                report_format=execution.report_format,
                file_path=normalized_file,
                classname=execution.classname,
                suite=execution.suite,
                full_name=execution.full_name,
                report_path=display,
                message=execution.message,
                line=execution.line,
            )
            executions.append(normalized)
            frameworks.add(normalized.framework)

    loaded.executions = tuple(executions)
    loaded.diagnostics.extend(diagnostics)
    loaded.files = tuple(display_files)
    loaded.frameworks = tuple(sorted(frameworks))
    return loaded
