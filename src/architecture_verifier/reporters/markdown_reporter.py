"""Minimal human-readable Markdown reporter (Phase 2 may enrich annotations)."""

from __future__ import annotations

import json

from architecture_verifier.core.models import Resource, RuleResult, Status, VerificationReport


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _resource_text(resource: Resource) -> str:
    if resource.path is None:
        return "-"
    if resource.line is not None:
        return f"`{resource.path}:{resource.line}`"
    return f"`{resource.path}`"


class MarkdownReporter:
    format = "markdown"
    filename = "report.md"

    def render(self, report: VerificationReport) -> str:
        data = report.to_dict()
        summary = data["summary"]
        arch = data["architecture"]
        target = data["target"]
        lines: list[str] = []
        lines.append("# Architecture Verification Report")
        lines.append("")
        lines.append(f"**Overall:** `{str(summary['overall']).upper()}`")
        lines.append("")
        lines.append(f"- Generated at: `{data['generated_at']}`")
        arch_bits: list[str] = []
        if arch.get("repository"):
            arch_bits.append(str(arch["repository"]) + (f"@{arch['ref']}" if arch.get("ref") else ""))
        if arch.get("spec_version"):
            arch_bits.append(f"spec `{arch['spec_version']}`")
        if arch.get("path"):
            arch_bits.append(f"path `{arch['path']}`")
        lines.append(f"- Architecture: {'; '.join(arch_bits) if arch_bits else '-'}")
        lines.append(f"- Target: `{target['path']}` (scope: `{target['scope']}`)")
        lines.append("")
        lines.append("## Summary")
        lines.append("")
        lines.append("| Status | Count |")
        lines.append("| --- | ---: |")
        counts = summary["counts"]
        for status in ("PASS", "FAIL", "WARNING", "NOT_VERIFIABLE", "SKIPPED"):
            lines.append(f"| {status} | {counts.get(status, 0)} |")
        lines.append("")
        diag_counts = summary["diagnostics"]
        lines.append(f"Diagnostics: {diag_counts.get('error', 0)} error(s), {diag_counts.get('warning', 0)} warning(s)")
        lines.append("")
        lines.append("## Results")
        lines.append("")
        if data["results"]:
            lines.append("| Rule | Title | Status | Severity | Source | Message |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
            for result in data["results"]:
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            _cell(result["rule_id"]),
                            _cell(result["title"]),
                            _cell(result["status"]),
                            _cell(result["severity"]),
                            _cell(result["source"]),
                            _cell(result["message"]),
                        ]
                    )
                    + " |"
                )
        else:
            lines.append("_No rule results._")
        lines.append("")

        interesting = [
            result for result in report.results if result.status in (Status.FAIL, Status.WARNING, Status.NOT_VERIFIABLE)
        ]
        if interesting:
            lines.append("## Findings")
            lines.append("")
            for result in interesting:
                lines.extend(self._render_result(result))
                lines.append("")

        lines.append("## Diagnostics")
        lines.append("")
        if data["diagnostics"]:
            lines.append("| Code | Severity | Resource | Message |")
            lines.append("| --- | --- | --- | --- |")
            for diagnostic in data["diagnostics"]:
                resource = Resource.from_dict(diagnostic.get("resource", {}))
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            _cell(diagnostic["code"]),
                            _cell(diagnostic["severity"]),
                            _cell(_resource_text(resource)),
                            _cell(diagnostic["message"]),
                        ]
                    )
                    + " |"
                )
        else:
            lines.append("_No diagnostics._")
        lines.append("")
        return "\n".join(lines)

    def _render_result(self, result: RuleResult) -> list[str]:
        lines: list[str] = []
        lines.append(f"### {result.status} — {result.rule_id}: {result.title}")
        lines.append("")
        lines.append(f"- Source: `{result.source}`")
        lines.append(f"- Severity: `{result.severity}`")
        lines.append(f"- Resource: {_resource_text(result.resource)}")
        lines.append(f"- Message: {result.message}")
        if result.recommendation:
            lines.append(f"- Recommendation: {result.recommendation}")
        lines.append("- Evidence:")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(result.evidence, indent=2, ensure_ascii=False, default=str))
        lines.append("```")
        return lines
