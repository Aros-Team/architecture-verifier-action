"""Terraform infrastructure inspector (HCL parsed with ``python-hcl2``).

Scans ``.tf`` files (and optionally ``.tf.json``) under the directories/files
listed in ``deployment.yaml`` ``terraform[].path``, or the whole target when
the model declares no Terraform paths. Detection uses the HCL parser, not
regex; line numbers come from the python-hcl2 parse tree.

Limitations: Terraform modules referenced through ``module`` blocks are not
followed recursively (only files present under the scanned paths); generated
or templated HCL (Terragrunt, ``.tfvars``, jsonnet) is not evaluated; HCL
functions/expressions are parsed as data and never executed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import hcl2

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity, Status
from architecture_verifier.identification.globs import matches_any, normalize_rel_path
from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.model.architecture import Policy

_TF_SUFFIXES = (".tf", ".tf.json")


@dataclass(frozen=True)
class _Resource:
    resource_type: str
    resource_name: str
    file: str
    line: int

    def to_evidence(self) -> dict[str, object]:
        return {
            "resource_type": self.resource_type,
            "resource_name": self.resource_name,
            "address": f"{self.resource_type}.{self.resource_name}",
            "file": self.file,
            "line": self.line,
        }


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
        message=f"Invalid terraform inspector parameters: {message}",
        evidence={"rule_id": rule.id},
        diagnostics=[diagnostic],
    )


def _collect_token_values(node: Any) -> list[str]:
    values: list[str] = []
    for child in getattr(node, "children", None) or []:
        value = getattr(child, "value", None)
        if value is not None:
            values.append(str(value))
        values.extend(_collect_token_values(child))
    return values


def _label_text(rule: Any, source_lines: list[str]) -> str:
    meta = getattr(rule, "meta", None)
    if meta is not None and getattr(meta, "line", None) == getattr(meta, "end_line", None):
        line_index = int(meta.line) - 1
        start = int(meta.column) - 1
        end = int(meta.end_column) - 1
        if 0 <= line_index < len(source_lines):
            raw = source_lines[line_index][start:end].strip()
            if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
                return raw[1:-1]
    values = [value for value in _collect_token_values(rule) if value not in ('"',)]
    return "".join(values)


def _parse_hcl_resources(source: str, rel_path: str) -> list[_Resource]:
    start = hcl2.parses(source)
    source_lines = source.splitlines()
    resources: list[_Resource] = []
    for body in getattr(start, "children", None) or []:
        if type(body).__name__ != "BodyRule":
            continue
        for block in getattr(body, "children", None) or []:
            if type(block).__name__ != "BlockRule":
                continue
            children = getattr(block, "children", None) or []
            if not children:
                continue
            block_type = "".join(_collect_token_values(children[0]))
            if block_type != "resource":
                continue
            labels = [
                _label_text(child, source_lines)
                for child in children[1:]
                if type(child).__name__ == "StringRule"
            ]
            if len(labels) < 2:
                continue
            meta = getattr(block, "meta", None)
            line = int(meta.line) if meta is not None and getattr(meta, "line", None) else 1
            resources.append(
                _Resource(
                    resource_type=labels[0],
                    resource_name=labels[1],
                    file=rel_path,
                    line=line,
                )
            )
    return resources


def _parse_tf_json_resources(source: str, rel_path: str) -> list[_Resource]:
    document = json.loads(source)
    if not isinstance(document, dict):
        raise ValueError("Terraform JSON file must contain a JSON object")
    raw_resources = document.get("resource")
    resources: list[_Resource] = []
    if isinstance(raw_resources, dict):
        for resource_type, names in raw_resources.items():
            if not isinstance(names, dict):
                continue
            for name in names:
                resources.append(_Resource(str(resource_type), str(name), rel_path, 1))
    elif isinstance(raw_resources, list):
        for entry in raw_resources:
            if not isinstance(entry, dict):
                continue
            for resource_type, names in entry.items():
                if not isinstance(names, dict):
                    continue
                for name in names:
                    resources.append(_Resource(str(resource_type), str(name), rel_path, 1))
    return resources


def _is_excluded(rel_path: str, context: InspectorContext) -> bool:
    if context.resolver.is_excluded(rel_path):
        return True
    scope_filter = context.config.filter_for_scope(context.scope)
    return bool(scope_filter.exclude and matches_any(rel_path, scope_filter.exclude))


def _walk_tf_files(directory: Path, root: Path, context: InspectorContext) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(directory, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if name != ".git" and not (current / name).is_symlink()
        )
        for filename in sorted(filenames):
            file_path = current / filename
            if file_path.is_symlink() or not filename.endswith(_TF_SUFFIXES):
                continue
            try:
                rel_path = normalize_rel_path(file_path.resolve(strict=False).relative_to(root_resolved).as_posix())
            except ValueError:
                continue
            if _is_excluded(rel_path, context):
                continue
            found.append((file_path, rel_path))
    return found


def _relative_display(path: Path, root: Path) -> str:
    try:
        return normalize_rel_path(path.resolve(strict=False).relative_to(root.resolve()).as_posix())
    except (OSError, ValueError):
        return str(path)


class TerraformInspector:
    name = "terraform"

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        params = rule.verification.params
        forbidden_raw = params.get("forbidden_resource_types")
        if (
            not isinstance(forbidden_raw, list)
            or not forbidden_raw
            or not all(isinstance(item, str) and item for item in forbidden_raw)
        ):
            return _invalid_params(rule, context, "params.forbidden_resource_types must be a non-empty list of strings")
        forbidden_types = sorted({str(item) for item in forbidden_raw})
        forbidden_set = set(forbidden_types)

        target_root = context.target_root
        root_resolved = target_root.resolve()
        diagnostics: list[Diagnostic] = []
        reasons: list[dict[str, object]] = []
        files: list[tuple[Path, str]] = []

        declared_paths = context.model.deployment.terraform
        if declared_paths:
            seen: set[Path] = set()
            for terraform_path in declared_paths:
                rel = terraform_path.path
                if os.path.isabs(rel) or rel.startswith("~"):
                    reasons.append({"reason": "unsafe_path", "path": rel})
                    diagnostics.append(
                        Diagnostic(
                            code=DiagnosticCode.PARSE_ERROR,
                            severity=Severity.WARNING,
                            message=f"Terraform path declared in deployment.yaml must be relative: '{rel}'",
                            resource=Resource(path=rel),
                            evidence={"terraform_path": rel},
                        )
                    )
                    continue
                candidate = target_root / rel
                try:
                    resolved = candidate.resolve(strict=False)
                except OSError:
                    resolved = candidate
                if resolved != root_resolved and root_resolved not in resolved.parents:
                    reasons.append({"reason": "unsafe_path", "path": rel})
                    diagnostics.append(
                        Diagnostic(
                            code=DiagnosticCode.PARSE_ERROR,
                            severity=Severity.WARNING,
                            message=f"Terraform path escapes the target directory: '{rel}'",
                            resource=Resource(path=rel),
                            evidence={"terraform_path": rel},
                        )
                    )
                    continue
                if not resolved.exists():
                    reason_path = normalize_rel_path(rel)
                    reasons.append(
                        {
                            "reason": "terraform_path_missing",
                            "path": reason_path,
                            "message": (
                                f"Terraform path '{reason_path}' declared in deployment.yaml does not exist "
                                "in the target repository"
                            ),
                        }
                    )
                    diagnostics.append(
                        Diagnostic(
                            code=DiagnosticCode.PARSE_ERROR,
                            severity=Severity.WARNING,
                            message=(
                                f"Terraform path '{reason_path}' declared in deployment.yaml does not exist "
                                "in the target repository"
                            ),
                            resource=Resource(path=reason_path),
                            evidence={"terraform_path": reason_path},
                        )
                    )
                    continue
                if resolved.is_file():
                    if not resolved.name.endswith(_TF_SUFFIXES):
                        reasons.append({"reason": "not_terraform_file", "path": rel})
                        continue
                    rel_file = _relative_display(resolved, root_resolved)
                    if _is_excluded(rel_file, context):
                        continue
                    if resolved not in seen:
                        seen.add(resolved)
                        files.append((resolved, rel_file))
                elif resolved.is_dir():
                    for file_path, rel_file in _walk_tf_files(resolved, root_resolved, context):
                        key = file_path.resolve(strict=False)
                        if key not in seen:
                            seen.add(key)
                            files.append((file_path, rel_file))
                else:
                    reasons.append({"reason": "unsafe_path", "path": rel})
                    diagnostics.append(
                        Diagnostic(
                            code=DiagnosticCode.PARSE_ERROR,
                            severity=Severity.WARNING,
                            message=f"Terraform path is not a regular file or directory: '{rel}'",
                            resource=Resource(path=normalize_rel_path(rel)),
                            evidence={"terraform_path": rel},
                        )
                    )
        else:
            files = _walk_tf_files(target_root, root_resolved, context)

        files.sort(key=lambda item: item[1])
        resources: list[_Resource] = []
        parse_failure_files: list[str] = []
        for file_path, rel_path in files:
            try:
                source = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                parse_failure_files.append(rel_path)
                reasons.append({"reason": "parse_error", "file": rel_path, "message": str(exc)})
                diagnostics.append(
                    Diagnostic(
                        code=DiagnosticCode.PARSE_ERROR,
                        severity=Severity.WARNING,
                        message=f"Failed to read Terraform file '{rel_path}': {exc}",
                        resource=Resource(path=rel_path),
                        evidence={"file": rel_path},
                    )
                )
                continue
            try:
                if rel_path.endswith(".tf.json"):
                    file_resources = _parse_tf_json_resources(source, rel_path)
                else:
                    file_resources = _parse_hcl_resources(source, rel_path)
            except Exception as exc:  # noqa: BLE001 - parser errors are reported as NOT_VERIFIABLE
                parse_failure_files.append(rel_path)
                detail = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
                reasons.append({"reason": "parse_error", "file": rel_path, "message": detail})
                diagnostics.append(
                    Diagnostic(
                        code=DiagnosticCode.PARSE_ERROR,
                        severity=Severity.WARNING,
                        message=(
                            f"Failed to parse Terraform file '{rel_path}' with the HCL parser: "
                            f"{type(exc).__name__}: {detail}"
                        ),
                        resource=Resource(path=rel_path),
                        evidence={"file": rel_path, "exception": type(exc).__name__},
                    )
                )
                continue
            resources.extend(file_resources)

        violations = sorted(
            (resource for resource in resources if resource.resource_type in forbidden_set),
            key=lambda item: (item.file, item.line, item.resource_type, item.resource_name),
        )
        scanned_files = [rel for _, rel in files]
        base_evidence: dict[str, object] = {
            "forbidden_resource_types": forbidden_types,
            "scanned_files": scanned_files,
            "resources_scanned": len(resources),
        }
        if declared_paths:
            base_evidence["terraform_paths"] = [item.path for item in declared_paths]
        if parse_failure_files:
            base_evidence["parse_error_files"] = parse_failure_files

        if violations:
            first = violations[0]
            if len(violations) == 1:
                message = (
                    f"Forbidden Terraform resource type '{first.resource_type}' found at "
                    f"{first.file}:{first.line} (resource '{first.resource_type}.{first.resource_name}')."
                )
            else:
                message = (
                    f"Found {len(violations)} forbidden Terraform resource(s); first: "
                    f"'{first.resource_type}.{first.resource_name}' at {first.file}:{first.line}."
                )
            if reasons:
                message += f" {len(reasons)} check(s) could not be completed (see evidence.unverified)."
            evidence = {
                **base_evidence,
                "violations": [resource.to_evidence() for resource in violations],
            }
            if reasons:
                evidence["unverified"] = reasons
            return InspectorOutcome(
                status=Status.FAIL,
                message=message,
                resource=Resource(path=first.file, line=first.line),
                evidence=evidence,
                recommendation=(
                    f"Remove or replace the forbidden resource type(s), or update policy {rule.id} / "
                    "the Terraform declarations in deployment.yaml if the resource is intentional."
                ),
                diagnostics=diagnostics,
            )

        if reasons:
            summary_parts: list[str] = []
            for reason in reasons[:3]:
                if reason["reason"] == "terraform_path_missing":
                    summary_parts.append(f"missing path '{reason['path']}'")
                elif reason["reason"] == "parse_error":
                    summary_parts.append(f"parse error in '{reason['file']}'")
                else:
                    summary_parts.append(str(reason["reason"]))
            summary = "; ".join(summary_parts)
            if len(reasons) > 3:
                summary += f"; and {len(reasons) - 3} more"
            first_path: str | None = None
            for reason in reasons:
                value = reason.get("file") or reason.get("path")
                if isinstance(value, str):
                    first_path = value
                    break
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=f"Cannot verify Terraform resource types: {summary}.",
                resource=Resource(path=first_path),
                evidence={**base_evidence, "violations": [], "unverified": reasons},
                recommendation=(
                    "Ensure the Terraform paths declared in deployment.yaml exist in the target repository, "
                    "contain valid HCL, and re-run."
                ),
                diagnostics=diagnostics,
            )

        return InspectorOutcome(
            status=Status.PASS,
            message=(
                f"Parsed {len(scanned_files)} Terraform file(s) with {len(resources)} resource(s); "
                f"none of the forbidden resource types were found ({', '.join(forbidden_types)})."
            ),
            evidence={**base_evidence, "violations": []},
        )
