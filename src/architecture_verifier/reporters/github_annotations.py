"""GitHub Actions workflow command annotations (``::error`` / ``::warning``).

Escaping follows GitHub's workflow command rules:

* message data: ``%`` -> ``%25``, ``\\r`` -> ``%0D``, ``\\n`` -> ``%0A``
* property values additionally escape ``:`` -> ``%3A`` and ``,`` -> ``%2C``

Paths are emitted relative to the inspected target/workspace when possible and
omitted if no safe relative path can be computed. PASS, SKIPPED and optional
NOT_VERIFIABLE results are never annotated as errors; required NOT_VERIFIABLE
results use a warning annotation.
"""

from __future__ import annotations

from pathlib import Path

from architecture_verifier.core.models import (
    Diagnostic,
    Resource,
    RuleResult,
    Severity,
    Status,
    VerificationReport,
)
from architecture_verifier.identification.globs import normalize_rel_path


def escape_message(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    return escape_message(text).replace(":", "%3A").replace(",", "%2C")


def _relative_path(path: str | None, target_root: Path | None) -> str | None:
    if not path:
        return None
    normalized = path.replace("\\", "/")
    candidate = Path(normalized)
    if not candidate.is_absolute():
        cleaned = normalize_rel_path(normalized)
        return cleaned or None
    base_candidates: list[Path] = []
    if target_root is not None:
        base_candidates.append(target_root.resolve())
    base_candidates.append(Path.cwd().resolve())
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        return None
    for base in base_candidates:
        try:
            relative = resolved.relative_to(base).as_posix()
        except ValueError:
            continue
        cleaned = normalize_rel_path(relative)
        if cleaned and not cleaned.startswith("../"):
            return cleaned
    return None


def _format_annotation(command: str, title: str, message: str, resource: Resource, target_root: Path | None) -> str:
    properties: list[str] = []
    path = _relative_path(resource.path, target_root)
    if path is not None:
        properties.append(f"file={escape_property(path)}")
        if resource.line is not None and resource.line >= 1:
            properties.append(f"line={resource.line}")
    properties.append(f"title={escape_property(title)}")
    return f"::{command} {','.join(properties)}::{escape_message(message)}"


def _result_annotation(result: RuleResult, severity: Severity) -> str | None:
    if result.status == Status.FAIL:
        if severity == Severity.ERROR:
            return "error"
        if severity == Severity.WARNING:
            return "warning"
        return "notice"
    if result.status == Status.WARNING:
        return "warning"
    if result.status == Status.NOT_VERIFIABLE and result.required:
        return "warning"
    return None


def _diagnostic_annotation(diagnostic: Diagnostic) -> str | None:
    if diagnostic.severity == Severity.ERROR:
        return "error"
    if diagnostic.severity == Severity.WARNING:
        return "warning"
    return None


def render_github_annotations(report: VerificationReport, *, target_root: Path | None = None) -> list[str]:
    """Render workflow command lines for FAIL/required-NOT_VERIFIABLE/diagnostics."""
    lines: list[str] = []
    for result in report.results:
        command: str | None
        if result.status == Status.WARNING:
            command = "warning"
        else:
            command = _result_annotation(result, result.severity)
        if command is None:
            continue
        title = f"{result.rule_id}: {result.title}"
        lines.append(
            _format_annotation(
                command,
                title,
                result.message or f"{result.rule_id} is {result.status}",
                result.resource,
                target_root,
            )
        )
    for diagnostic in report.diagnostics:
        command = _diagnostic_annotation(diagnostic)
        if command is None:
            continue
        lines.append(
            _format_annotation(
                command,
                f"Architecture verifier diagnostic: {diagnostic.code}",
                diagnostic.message,
                diagnostic.resource,
                target_root,
            )
        )
    return lines


__all__ = [
    "escape_message",
    "escape_property",
    "render_github_annotations",
]
