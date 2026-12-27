"""ADR (Architecture Decision Record) inspector.

Reads Markdown ADR files from the architecture repository's ``decisions``
directory (``decisions.directory`` in the manifest, default ``decisions``),
finds the heading ``# ADR-0001: Title``, reads ``- **Estado:** <value>`` and
checks required ``##`` sections. Only data files are read; nothing is executed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity, Status
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.model.architecture import Policy

DEFAULT_REQUIRED_SECTIONS: tuple[str, ...] = (
    "Estado",
    "Contexto",
    "Problema",
    "Decisión",
    "Alternativas consideradas",
    "Consecuencias",
    "Reglas o restricciones derivadas",
    "Referencias relacionadas",
)
DEFAULT_REQUIRED_STATUS = "Aceptado"

_STATUS_RE = re.compile(
    r"^\s*(?:[-*]\s*)?\*\*\s*Estado\s*(?::\s*\*\*|\*\*\s*:)\s*(.+?)\s*$",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^#\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class _AdrDocument:
    file: str
    status: str | None
    sections: tuple[str, ...]


def _invalid_params(rule: Policy, context: InspectorContext, message: str) -> InspectorOutcome:
    policies_path = context.model.model_files.get("policies", "model/policies.yaml")
    diagnostic = Diagnostic(
        code=DiagnosticCode.MODEL_VALIDATION_ERROR,
        severity=Severity.ERROR,
        message=f"Policy '{rule.id}': {message}",
        resource=Resource(path=policies_path),
        evidence={"rule_id": rule.id, "params": rule.verification.params},
    )
    return InspectorOutcome(
        status=Status.NOT_VERIFIABLE,
        message=f"Invalid adr inspector parameters: {message}",
        evidence={"rule_id": rule.id},
        diagnostics=[diagnostic],
    )


def _parse_adr(text: str, decision: str) -> tuple[bool, _AdrDocument | None]:
    """Parse ADR text; returns (heading_matched, parsed document)."""
    in_fence = False
    heading_matched = False
    status: str | None = None
    sections: list[str] = []
    title_pattern = re.compile(rf"^#\s+{re.escape(decision)}\s*:\s*\S")
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if title_pattern.match(line):
            heading_matched = True
            continue
        if line.startswith("## ") and not line.startswith("### "):
            heading = line[3:].strip().rstrip("#").strip().rstrip(":").strip()
            if heading:
                sections.append(heading)
            continue
        if status is None:
            match = _STATUS_RE.match(line)
            if match is not None:
                status = match.group(1).strip().strip("`").strip()
    if not heading_matched:
        return False, None
    return True, _AdrDocument(file="", status=status, sections=tuple(sections))


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def _walk_markdown_files(directory: Path, architecture_root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    files: list[tuple[Path, str]] = []
    errors: list[str] = []
    root_resolved = architecture_root.resolve()
    try:
        directory_resolved = directory.resolve(strict=True)
    except OSError as exc:
        return [], [f"{exc}"]
    for dirpath, dirnames, filenames in os.walk(directory_resolved, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if name != ".git" and not (current / name).is_symlink()
        )
        for filename in sorted(filenames):
            if not filename.lower().endswith(".md"):
                continue
            path = current / filename
            if path.is_symlink():
                continue
            try:
                rel = normalize_rel_path(path.resolve(strict=False).relative_to(root_resolved).as_posix())
            except (OSError, ValueError) as exc:
                errors.append(f"{path}: {exc}")
                continue
            files.append((path, rel))
    return files, errors


class AdrInspector:
    name = "adr"

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        params = rule.verification.params
        decision = params.get("decision")
        if not isinstance(decision, str) or not decision.strip():
            return _invalid_params(rule, context, "params.decision must be a non-empty string")
        decision = decision.strip()
        required_status_raw = params.get("required_status", DEFAULT_REQUIRED_STATUS)
        if not isinstance(required_status_raw, str) or not required_status_raw.strip():
            return _invalid_params(rule, context, "params.required_status must be a non-empty string")
        required_status = required_status_raw.strip()
        required_sections_raw = params.get("required_sections", list(DEFAULT_REQUIRED_SECTIONS))
        if (
            not isinstance(required_sections_raw, list)
            or not all(isinstance(item, str) and item.strip() for item in required_sections_raw)
        ):
            return _invalid_params(rule, context, "params.required_sections must be a list of non-empty strings")
        required_sections = [item.strip() for item in required_sections_raw]

        architecture_root = context.model.root
        decisions_directory = context.model.decisions_directory
        if os.path.isabs(decisions_directory) or decisions_directory.startswith("~"):
            return InspectorOutcome(
                status=Status.FAIL,
                message=f"Decisions directory must be relative to the architecture repository: '{decisions_directory}'",
                resource=Resource(path=decisions_directory),
                evidence={
                    "decision": decision,
                    "reason": "decisions_directory_missing",
                    "decisions_directory": decisions_directory,
                },
                recommendation="Set decisions.directory in architecture.yaml to a directory inside the architecture repository.",
            )
        directory = architecture_root / decisions_directory
        directory_display = normalize_rel_path(decisions_directory)
        try:
            resolved_dir = directory.resolve(strict=False)
            root_resolved = architecture_root.resolve()
            inside_root = resolved_dir == root_resolved or root_resolved in resolved_dir.parents
        except OSError:
            inside_root = False
        if not inside_root:
            return InspectorOutcome(
                status=Status.FAIL,
                message=f"Decisions directory escapes the architecture repository: '{decisions_directory}'",
                resource=Resource(path=directory_display),
                evidence={
                    "decision": decision,
                    "reason": "decisions_directory_missing",
                    "decisions_directory": directory_display,
                },
                recommendation="Keep the decisions directory inside the architecture repository.",
            )
        if not directory.exists() or not directory.is_dir():
            return InspectorOutcome(
                status=Status.FAIL,
                message=(
                    f"ADR {decision} was not found: decisions directory '{directory_display}' does not exist "
                    "in the architecture repository."
                ),
                resource=Resource(path=directory_display),
                evidence={
                    "decision": decision,
                    "reason": "decisions_directory_missing",
                    "decisions_directory": directory_display,
                    "required_status": required_status,
                    "required_sections": required_sections,
                },
                recommendation=f"Add {decision} as Markdown under '{directory_display}' with the required status and sections.",
            )

        markdown_files, walk_errors = _walk_markdown_files(directory, architecture_root)
        diagnostics: list[Diagnostic] = []
        for error in walk_errors:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.PARSE_ERROR,
                    severity=Severity.WARNING,
                    message=f"Failed to inspect decisions directory '{directory_display}': {error}",
                    resource=Resource(path=directory_display),
                    evidence={"decisions_directory": directory_display},
                )
            )
        if walk_errors:
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=f"Could not read the decisions directory '{directory_display}' to verify {decision}.",
                resource=Resource(path=directory_display),
                evidence={"decision": decision, "errors": walk_errors},
                recommendation="Ensure the architecture repository's decisions directory is readable.",
                diagnostics=diagnostics,
            )

        matched: list[_AdrDocument] = []
        parse_errors: list[dict[str, str]] = []
        filename_candidates: list[str] = []
        for path, rel_path in markdown_files:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                parse_errors.append({"file": rel_path, "message": str(exc)})
                diagnostics.append(
                    Diagnostic(
                        code=DiagnosticCode.PARSE_ERROR,
                        severity=Severity.WARNING,
                        message=f"Failed to read ADR file '{rel_path}' as UTF-8 Markdown: {exc}",
                        resource=Resource(path=rel_path),
                        evidence={"file": rel_path},
                    )
                )
                continue
            matched_heading, document = _parse_adr(text, decision)
            if matched_heading and document is not None:
                matched.append(_AdrDocument(file=rel_path, status=document.status, sections=document.sections))
            elif path.stem == decision or path.stem.startswith(f"{decision}-") or path.stem.startswith(f"{decision}_"):
                filename_candidates.append(rel_path)

        if not matched and filename_candidates:
            detail = (
                f"ADR file(s) named for {decision} do not contain a valid heading '# {decision}: <title>': "
                + ", ".join(filename_candidates)
            )
            for rel_path in filename_candidates:
                diagnostics.append(
                    Diagnostic(
                        code=DiagnosticCode.PARSE_ERROR,
                        severity=Severity.WARNING,
                        message=detail,
                        resource=Resource(path=rel_path),
                        evidence={"decision": decision, "file": rel_path, "expected_heading": f"# {decision}: <title>"},
                    )
                )
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=f"Cannot verify ADR {decision}: malformed ADR file(s) ({', '.join(filename_candidates)}).",
                resource=Resource(path=filename_candidates[0]),
                evidence={
                    "decision": decision,
                    "searched_directory": directory_display,
                    "parse_errors": [{"file": path, "reason": "missing_or_malformed_heading"} for path in filename_candidates],
                    "unverified": [{"reason": "adr_parse_error", "files": filename_candidates}],
                },
                recommendation=f"Fix the ADR file so it starts with a heading '# {decision}: <short title>'.",
                diagnostics=diagnostics,
            )

        if len(matched) > 1:
            files = sorted(document.file for document in matched)
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.PARSE_ERROR,
                    severity=Severity.WARNING,
                    message=f"Multiple ADR files define heading '{decision}': {', '.join(files)}",
                    resource=Resource(path=files[0]),
                    evidence={"decision": decision, "files": files},
                )
            )
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=f"Cannot verify ADR {decision}: multiple ADR files define '# {decision}: ...' ({', '.join(files)}).",
                resource=Resource(path=files[0]),
                evidence={
                    "decision": decision,
                    "searched_directory": directory_display,
                    "ambiguous_files": files,
                    "unverified": [{"reason": "adr_ambiguous", "files": files}],
                },
                recommendation=f"Keep exactly one ADR heading for {decision} in '{directory_display}'.",
                diagnostics=diagnostics,
            )

        if not matched:
            if parse_errors:
                return InspectorOutcome(
                    status=Status.NOT_VERIFIABLE,
                    message=f"Could not parse ADR files in '{directory_display}' to verify {decision}.",
                    resource=Resource(path=parse_errors[0]["file"]),
                    evidence={
                        "decision": decision,
                        "searched_directory": directory_display,
                        "parse_errors": parse_errors,
                        "unverified": [{"reason": "adr_parse_error"}],
                    },
                    recommendation="Fix the unreadable ADR file(s) in the architecture repository.",
                    diagnostics=diagnostics,
                )
            return InspectorOutcome(
                status=Status.FAIL,
                message=(
                    f"ADR {decision} was not found in '{directory_display}' "
                    f"(expected heading '# {decision}: ...')."
                ),
                resource=Resource(path=directory_display),
                evidence={
                    "decision": decision,
                    "reason": "adr_not_found",
                    "searched_directory": directory_display,
                    "files_searched": [rel for _, rel in markdown_files],
                    "required_status": required_status,
                    "required_sections": required_sections,
                },
                recommendation=f"Add an ADR under '{directory_display}' with heading '# {decision}: <title>'.",
            )

        document = matched[0]
        reasons: list[dict[str, object]] = []
        status_matches = document.status is not None and document.status.casefold() == required_status.casefold()
        if not status_matches:
            reasons.append(
                {
                    "reason": "required_status_mismatch",
                    "expected": required_status,
                    "actual": document.status,
                }
            )
        section_lookup = {_normalize(section) for section in document.sections}
        missing_sections: list[str] = []
        for section in required_sections:
            section_key = _normalize(section)
            present = section_key in section_lookup
            if not present and section_key == _normalize("Estado") and document.status is not None:
                present = True
            if not present:
                missing_sections.append(section)
        if missing_sections:
            reasons.append({"reason": "missing_sections", "sections": missing_sections})

        evidence: dict[str, object] = {
            "decision": decision,
            "file": document.file,
            "status": document.status,
            "required_status": required_status,
            "sections": list(document.sections),
            "required_sections": required_sections,
            "missing_sections": missing_sections,
        }
        if reasons:
            evidence["violations"] = reasons
            details: list[str] = []
            if not status_matches:
                actual = document.status if document.status is not None else "missing"
                details.append(f"status is '{actual}', expected '{required_status}'")
            if missing_sections:
                details.append("missing section(s): " + ", ".join(missing_sections))
            return InspectorOutcome(
                status=Status.FAIL,
                message=f"ADR {decision} ({document.file}) does not meet requirements: {'; '.join(details)}.",
                resource=Resource(path=document.file),
                evidence=evidence,
                recommendation=(
                    f"Update {document.file} with status '{required_status}' and the required sections, "
                    "or adjust params in the policy if the requirement changed."
                ),
            )

        return InspectorOutcome(
            status=Status.PASS,
            message=(
                f"ADR {decision} ({document.file}) has status '{document.status}' and all "
                f"{len(required_sections)} required section(s)."
            ),
            evidence={**evidence, "violations": []},
        )
