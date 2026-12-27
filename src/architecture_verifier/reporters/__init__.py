"""Report writers for JSON and Markdown outputs."""

from __future__ import annotations

from pathlib import Path

from architecture_verifier.core.models import VerificationReport
from architecture_verifier.reporters.base import Reporter
from architecture_verifier.reporters.github_annotations import render_github_annotations
from architecture_verifier.reporters.json_reporter import JsonReporter
from architecture_verifier.reporters.markdown_reporter import MarkdownReporter

REPORTERS: dict[str, Reporter] = {
    "json": JsonReporter(),
    "markdown": MarkdownReporter(),
}
REPORT_FORMAT_CHOICES: tuple[str, ...] = ("both", "json", "markdown")


def formats_for(report_format: str) -> tuple[str, ...]:
    if report_format == "both":
        return ("json", "markdown")
    if report_format in REPORTERS:
        return (report_format,)
    raise ValueError(f"Unsupported report format: {report_format!r}")


def write_reports(report: VerificationReport, report_dir: str | Path, report_format: str) -> dict[str, Path]:
    """Write the requested report format(s) into ``report_dir``.

    Returns a mapping from reporter format (``json``/``markdown``) to path.
    """
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for fmt in formats_for(report_format):
        reporter = REPORTERS[fmt]
        target = directory / reporter.filename
        target.write_text(reporter.render(report), encoding="utf-8")
        written[fmt] = target
    return written


__all__ = [
    "REPORTERS",
    "REPORT_FORMAT_CHOICES",
    "JsonReporter",
    "MarkdownReporter",
    "Reporter",
    "formats_for",
    "render_github_annotations",
    "write_reports",
]
