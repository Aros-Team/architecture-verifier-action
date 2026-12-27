"""JSON reporter producing the contract report shape."""

from __future__ import annotations

import json

from architecture_verifier.core.models import VerificationReport


class JsonReporter:
    format = "json"
    filename = "report.json"

    def render(self, report: VerificationReport) -> str:
        return json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n"
