"""Target-backed annotation source for identification and test annotations.

``FileAnnotationSource`` implements the existing ``AnnotationSource`` protocol
(used by ``IdentificationResolver``) and additionally scans all supported
source files in the target for ``@architecture-rule`` annotations. Scanning is
lazy per file for identification, and cached as a whole for rule annotations.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from architecture_verifier.annotations.base import AnnotationParseError
from architecture_verifier.annotations.extract import (
    AnnotationIssue,
    ParsedFileAnnotations,
    RuleAnnotationAssociation,
    parse_file_annotations,
)
from architecture_verifier.annotations.registry import AnnotationAdapterRegistry
from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.identification.annotations import SourceAnnotations
from architecture_verifier.identification.globs import matches_any, normalize_rel_path

_ALWAYS_SKIPPED_DIRS = frozenset({".git"})


@dataclass
class RuleAnnotationScanResult:
    """Result of scanning the target for test rule annotations."""

    associations_by_rule: dict[str, list[RuleAnnotationAssociation]] = field(default_factory=dict)
    issues_by_rule: dict[str, list[AnnotationIssue]] = field(default_factory=dict)
    duplicate_rules: set[str] = field(default_factory=set)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    scanned_files: tuple[str, ...] = ()
    files_with_rule_annotations: tuple[str, ...] = ()
    parse_errors: tuple[str, ...] = ()


class FileAnnotationSource:
    """Discover source annotations in the target tree.

    Exclusions combine ``identification.yaml`` exclude globs and scope exclude
    globs; a non-empty scope include list restricts scanning to matching files.
    """

    def __init__(
        self,
        target_root: Path,
        *,
        known_module_ids: frozenset[str] = frozenset(),
        known_layer_ids: frozenset[str] = frozenset(),
        known_rule_ids: frozenset[str] = frozenset(),
        exclude_globs: tuple[str, ...] = (),
        include_globs: tuple[str, ...] = (),
        registry: AnnotationAdapterRegistry | None = None,
    ) -> None:
        self._target_root = target_root
        self._known_rule_ids = known_rule_ids
        self._exclude_globs = exclude_globs
        self._include_globs = include_globs
        self._registry = registry or AnnotationAdapterRegistry()
        self._cache: dict[str, ParsedFileAnnotations | None] = {}
        self._parse_failures: set[str] = set()
        self._rule_scan_result: RuleAnnotationScanResult | None = None
        # The resolver also uses known module/layer IDs; kept for clarity when
        # constructing sources directly in tests.
        self._known_module_ids = known_module_ids
        self._known_layer_ids = known_layer_ids

    def _enabled(self, rel_path: str) -> bool:
        normalized = normalize_rel_path(rel_path)
        if matches_any(normalized, self._exclude_globs):
            return False
        if self._include_globs and not matches_any(normalized, self._include_globs):
            return False
        return True

    def _parse(self, rel_path: str) -> ParsedFileAnnotations | None:
        normalized = normalize_rel_path(rel_path)
        if normalized in self._cache:
            return self._cache[normalized]
        if not self._enabled(normalized):
            self._cache[normalized] = None
            return None
        adapter = self._registry.adapter_for(normalized)
        if adapter is None:
            self._cache[normalized] = None
            return None
        candidate = self._target_root / normalized
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            self._cache[normalized] = None
            return None
        root_resolved = self._target_root.resolve()
        if resolved != root_resolved and root_resolved not in resolved.parents:
            self._cache[normalized] = None
            return None
        if not resolved.is_file():
            self._cache[normalized] = None
            return None
        try:
            source = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            self._parse_failures.add(normalized)
            self._cache[normalized] = ParsedFileAnnotations()
            return self._cache[normalized]
        try:
            extracted = adapter.extract(source, normalized)
        except AnnotationParseError:
            self._parse_failures.add(normalized)
            self._cache[normalized] = ParsedFileAnnotations()
            return self._cache[normalized]
        parsed = parse_file_annotations(
            file=normalized,
            source_lines=source.splitlines(),
            comments=extracted.comments,
            tests=extracted.tests,
            known_rule_ids=self._known_rule_ids,
        )
        self._cache[normalized] = parsed
        return parsed

    # AnnotationSource protocol ------------------------------------------------
    def annotations_for(self, path: str) -> SourceAnnotations:
        parsed = self._parse(path)
        if parsed is None:
            return SourceAnnotations.empty()
        return parsed.source_annotations

    # Test annotation scan -----------------------------------------------------
    def rule_scan(self) -> RuleAnnotationScanResult:
        if self._rule_scan_result is not None:
            return self._rule_scan_result

        result = RuleAnnotationScanResult()
        root_resolved = self._target_root.resolve()
        scanned: list[str] = []
        annotated_files: set[str] = set()
        diagnostics: list[Diagnostic] = []
        associations_by_rule: dict[str, list[RuleAnnotationAssociation]] = {}
        issues_by_rule: dict[str, list[AnnotationIssue]] = {}

        for dirpath, dirnames, filenames in os.walk(self._target_root, followlinks=False):
            current = Path(dirpath)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in _ALWAYS_SKIPPED_DIRS and not (current / name).is_symlink()
            )
            for filename in sorted(filenames):
                file_path = current / filename
                if file_path.is_symlink():
                    continue
                try:
                    rel_path = file_path.resolve(strict=False).relative_to(root_resolved).as_posix()
                except ValueError:
                    continue
                rel_path = normalize_rel_path(rel_path)
                if self._registry.adapter_for(rel_path) is None or not self._enabled(rel_path):
                    continue
                parsed = self._parse(rel_path)
                if parsed is None:
                    continue
                scanned.append(rel_path)
                if parsed.associations or parsed.issues or parsed.diagnostics:
                    annotated_files.add(rel_path)
                diagnostics.extend(parsed.diagnostics)
                for association in parsed.associations:
                    associations_by_rule.setdefault(association.rule_id, []).append(association)
                for issue in parsed.issues:
                    issues_by_rule.setdefault(issue.rule_id, []).append(issue)

        duplicate_rules: set[str] = set()
        for rule_id, occurrences in sorted(associations_by_rule.items()):
            if len(occurrences) <= 1:
                continue
            duplicate_rules.add(rule_id)
            first = occurrences[0]
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.DUPLICATE_ANNOTATION,
                    severity=Severity.WARNING,
                    message=(
                        f"Rule '{rule_id}' is mapped to {len(occurrences)} tests or repeated annotations; "
                        "one rule may map to exactly one test in this verifier version"
                    ),
                    resource=Resource(path=first.file, line=first.line),
                    evidence={
                        "rule_id": rule_id,
                        "occurrences": [occurrence.occurrence() for occurrence in occurrences],
                    },
                )
            )

        result.associations_by_rule = associations_by_rule
        result.issues_by_rule = issues_by_rule
        result.duplicate_rules = duplicate_rules
        result.diagnostics = diagnostics
        result.scanned_files = tuple(scanned)
        result.files_with_rule_annotations = tuple(sorted(annotated_files))
        result.parse_errors = tuple(sorted(self._parse_failures))
        self._rule_scan_result = result
        return result
