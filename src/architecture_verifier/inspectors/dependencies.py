"""Shared engine for static forbidden-dependency inspectors (modules and layers)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity, Status
from architecture_verifier.identification.resolver import FileIdentification
from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.model.architecture import Policy


@dataclass(frozen=True)
class _DimensionSpec:
    dimension: str
    source_key: str
    target_key: str
    source_field: str
    target_field: str


_MODULE_SPEC = _DimensionSpec(
    dimension="module",
    source_key="from",
    target_key="to",
    source_field="source_module",
    target_field="target_module",
)
_LAYER_SPEC = _DimensionSpec(
    dimension="layer",
    source_key="from_layer",
    target_key="to_layer",
    source_field="source_layer",
    target_field="target_layer",
)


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
        message=f"Invalid inspector parameters: {message}",
        evidence={"rule_id": rule.id},
        diagnostics=[diagnostic],
    )


def _dedup_reasons(reasons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for reason in reasons:
        key = json.dumps(reason, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            result.append(reason)
    return result


def _reason_text(reason: dict[str, Any]) -> str:
    kind = reason.get("reason")
    if kind == "conflicting_source_identification":
        return f"conflicting identification for source file(s) {', '.join(reason.get('files', []))}"
    if kind == "unparseable_source_files":
        return f"source file(s) could not be parsed: {', '.join(reason.get('files', []))}"
    if kind == "no_source_files":
        return str(reason.get("message", "no source files identified"))
    if kind == "conflicting_target_identification":
        candidates = ", ".join(reason.get("candidates", []))
        return (
            f"conflicting target identification for import '{reason.get('import')}' at "
            f"{reason.get('file')}:{reason.get('line')} (candidates: {candidates or 'unknown'})"
        )
    return str(kind)


def verify_forbidden_dependencies(
    rule: Policy, context: InspectorContext, *, dimension: str
) -> InspectorOutcome:
    """Evaluate ``params.forbidden`` pairs for modules or layers.

    Truthfulness rules:
    * FAIL only when an actual forbidden import between two identified elements
      is found (evidence lists file, line, import statement, source and target).
    * NOT_VERIFIABLE when a pair has no identified source files, when source or
      target identification conflicts, or when a source file could not be
      parsed; never PASS in those cases.
    * PASS only when every forbidden pair had identified source files scanned
      with no conflict, parse error, or forbidden import.
    """
    spec = _MODULE_SPEC if dimension == "module" else _LAYER_SPEC
    params = rule.verification.params
    raw_forbidden = params.get("forbidden")
    if not isinstance(raw_forbidden, list) or not raw_forbidden:
        return _invalid_params(rule, context, "params.forbidden must be a non-empty list")
    pairs: list[tuple[str, str]] = []
    forbidden_evidence: list[dict[str, str]] = []
    for index, entry in enumerate(raw_forbidden):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get(spec.source_key), str)
            or not isinstance(entry.get(spec.target_key), str)
        ):
            return _invalid_params(
                rule,
                context,
                f"params.forbidden[{index}] must be an object with string '{spec.source_key}' and '{spec.target_key}'",
            )
        source_id = entry[spec.source_key]
        target_id = entry[spec.target_key]
        pairs.append((source_id, target_id))
        forbidden_evidence.append({spec.source_key: source_id, spec.target_key: target_id})

    scan = context.source_scan()
    resolver = context.resolver
    ident_cache: dict[str, FileIdentification] = {}

    def identification_for(path: str) -> FileIdentification:
        cached = ident_cache.get(path)
        if cached is None:
            cached = resolver.identify(path)
            ident_cache[path] = cached
        return cached

    def dimension_of(ident: FileIdentification) -> tuple[str | None, frozenset[str], bool]:
        if spec.dimension == "module":
            return ident.module_id, ident.module_candidates, ident.module_conflict
        return ident.layer_id, ident.layer_candidates, ident.layer_conflict

    all_supported_files = sorted(set(scan.files) | set(scan.parse_errors))

    findings: list[dict[str, Any]] = []
    reasons: list[dict[str, Any]] = []
    relevant_diagnostics: list[Diagnostic] = []
    evaluated_files: dict[str, list[str]] = {}
    clean_source_files: set[str] = set()

    for source_id, target_id in pairs:
        pair_evidence = {spec.source_key: source_id, spec.target_key: target_id}
        clean_sources: list[str] = []
        conflicted_sources: list[str] = []
        unparseable_sources: list[str] = []

        for path in all_supported_files:
            entity_id, candidates, conflict = dimension_of(identification_for(path))
            is_candidate = entity_id == source_id or (conflict and source_id in candidates)
            if not is_candidate:
                continue
            if conflict:
                conflicted_sources.append(path)
            elif path in scan.parse_errors:
                unparseable_sources.append(path)
                relevant_diagnostics.append(scan.parse_errors[path])
            elif entity_id == source_id:
                clean_sources.append(path)

        evaluated_files[source_id] = sorted(set(evaluated_files.get(source_id, [])) | set(clean_sources))
        clean_source_files.update(clean_sources)

        if conflicted_sources:
            reasons.append(
                {
                    "reason": "conflicting_source_identification",
                    "files": conflicted_sources,
                    "pair": pair_evidence,
                }
            )
        if unparseable_sources:
            reasons.append(
                {
                    "reason": "unparseable_source_files",
                    "files": unparseable_sources,
                    "pair": pair_evidence,
                }
            )
        if not clean_sources and not conflicted_sources and not unparseable_sources:
            reasons.append(
                {
                    "reason": "no_source_files",
                    "message": (
                        f"no source files identified for {spec.dimension} '{source_id}' "
                        f"(forbidden {source_id} -> {target_id})"
                    ),
                    "pair": pair_evidence,
                }
            )

        for path in clean_sources:
            for ref in scan.imports_for(path):
                resolution = resolver.resolve_import(ref)
                if spec.dimension == "module":
                    target_entity = resolution.module_id
                    target_candidates = resolution.module_candidates
                    target_conflict = resolution.module_conflict
                else:
                    target_entity = resolution.layer_id
                    target_candidates = resolution.layer_candidates
                    target_conflict = resolution.layer_conflict
                if target_conflict:
                    reasons.append(
                        {
                            "reason": "conflicting_target_identification",
                            "file": path,
                            "line": ref.line,
                            "import": ref.target,
                            "statement": ref.raw,
                            "candidates": sorted(target_candidates),
                            "pair": pair_evidence,
                        }
                    )
                    continue
                if target_entity == target_id:
                    finding: dict[str, Any] = {
                        "file": path,
                        "line": ref.line,
                        "import": ref.target,
                        "statement": ref.raw,
                        "language": ref.language,
                        spec.source_field: source_id,
                        spec.target_field: target_id,
                    }
                    if resolution.target_path is not None:
                        finding["target_file"] = resolution.target_path
                    findings.append(finding)

    # One finding per statement/target pair; keep the shortest matching target string.
    findings_by_key: dict[tuple[str, int, str, str], dict[str, Any]] = {}
    for finding in findings:
        key = (
            finding["file"],
            finding["line"],
            finding["statement"],
            finding[spec.target_field],
        )
        existing = findings_by_key.get(key)
        if existing is None or (len(finding["import"]), finding["import"]) < (
            len(existing["import"]),
            existing["import"],
        ):
            findings_by_key[key] = finding
    sorted_findings = sorted(
        findings_by_key.values(),
        key=lambda item: (item["file"], item["line"], item[spec.target_field], item["import"]),
    )
    unique_reasons = _dedup_reasons(reasons)
    imports_scanned = sum(len(scan.imports_for(path)) for path in clean_source_files)

    base_evidence: dict[str, Any] = {
        "forbidden": forbidden_evidence,
        "scanned_files": len(clean_source_files),
        "imports_scanned": imports_scanned,
        "evaluated_files": {key: value for key, value in sorted(evaluated_files.items())},
    }

    if sorted_findings:
        first = sorted_findings[0]
        if len(sorted_findings) == 1:
            message = (
                f"Forbidden {spec.dimension} dependency: {spec.dimension} '{first[spec.source_field]}' imports "
                f"{spec.dimension} '{first[spec.target_field]}' at {first['file']}:{first['line']} "
                f"({first['statement']})."
            )
        else:
            message = (
                f"Found {len(sorted_findings)} forbidden {spec.dimension} dependency imports; first: "
                f"{spec.dimension} '{first[spec.source_field]}' imports {spec.dimension} "
                f"'{first[spec.target_field]}' at {first['file']}:{first['line']} ({first['statement']})."
            )
        if unique_reasons:
            message += f" {len(unique_reasons)} check(s) could not be completed (see evidence.unverified)."
        evidence = {
            **base_evidence,
            "violations": sorted_findings,
        }
        if unique_reasons:
            evidence["unverified"] = unique_reasons
        return InspectorOutcome(
            status=Status.FAIL,
            message=message,
            resource=Resource(path=first["file"], line=first["line"]),
            evidence=evidence,
            recommendation=(
                f"Remove the forbidden import(s), or if the dependency is intentional update policy "
                f"{rule.id} or the identification conventions in identification.yaml."
            ),
            diagnostics=relevant_diagnostics,
        )

    if unique_reasons:
        summary = "; ".join(_reason_text(reason) for reason in unique_reasons[:3])
        if len(unique_reasons) > 3:
            summary += f"; and {len(unique_reasons) - 3} more"
        first_path: str | None = None
        for reason in unique_reasons:
            if reason.get("files"):
                first_path = reason["files"][0]
                break
            if reason.get("file"):
                first_path = reason["file"]
                break
        return InspectorOutcome(
            status=Status.NOT_VERIFIABLE,
            message=f"Cannot verify forbidden {spec.dimension} dependencies: {summary}.",
            resource=Resource(path=first_path) if first_path else Resource(),
            evidence={
                **base_evidence,
                "violations": [],
                "unverified": unique_reasons,
            },
            recommendation=(
                f"Map source files to model {spec.dimension}s through identification.yaml conventions or "
                f"@architecture-{spec.dimension} annotations, fix parse errors, resolve identification "
                "conflicts, and re-run."
            ),
            diagnostics=relevant_diagnostics,
        )

    pair_text = ", ".join(f"{source_id} -> {target_id}" for source_id, target_id in pairs)
    return InspectorOutcome(
        status=Status.PASS,
        message=(
            f"Verified {len(clean_source_files)} source file(s) and {imports_scanned} import(s); "
            f"no forbidden {spec.dimension} dependencies found ({pair_text})."
        ),
        evidence={**base_evidence, "violations": []},
    )
