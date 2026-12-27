"""Reporter protocol for rendering a VerificationReport."""

from __future__ import annotations

from typing import Protocol

from architecture_verifier.core.models import VerificationReport


class Reporter(Protocol):
    """Renders a report to text and knows its output file name."""

    format: str
    filename: str

    def render(self, report: VerificationReport) -> str:
        ...
