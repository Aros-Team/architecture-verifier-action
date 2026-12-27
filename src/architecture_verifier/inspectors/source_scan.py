"""Scan a consumer target and extract imports from supported source files."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import matches_any, normalize_rel_path
from architecture_verifier.identification.resolver import IdentificationResolver
from architecture_verifier.inspectors.imports.base import ImportReference
from architecture_verifier.inspectors.imports.registry import ImportAdapterRegistry

_ALWAYS_SKIPPED_DIRS = frozenset({".git"})


@dataclass
class SourceScan:
    """Result of scanning supported source files under a target root."""

    root: Path
    files: tuple[str, ...] = ()
    imports_by_file: dict[str, tuple[ImportReference, ...]] = field(default_factory=dict)
    diagnostics: tuple[Diagnostic, ...] = ()
    parse_errors: dict[str, Diagnostic] = field(default_factory=dict)
    excluded_files: tuple[str, ...] = ()

    def imports_for(self, rel_path: str) -> tuple[ImportReference, ...]:
        return self.imports_by_file.get(normalize_rel_path(rel_path), ())


def scan_target(
    root: Path,
    resolver: IdentificationResolver,
    *,
    registry: ImportAdapterRegistry | None = None,
    include: tuple[str, ...] = (),
    exclude: tuple[str, ...] = (),
) -> SourceScan:
    """Walk ``root`` (without following symlinks) and parse supported files.

    Files matching ``identification.yaml`` exclude globs, extra ``exclude``
    globs, or not matching non-empty ``include`` globs are skipped. Files whose
    extension has no registered adapter are ignored. Files that fail to read or
    parse produce a ``PARSE_ERROR`` diagnostic and are recorded in
    ``parse_errors`` so inspectors can mark affected rules ``NOT_VERIFIABLE``.
    """
    adapter_registry = registry or ImportAdapterRegistry()
    root_resolved = root.resolve()
    files: list[str] = []
    imports_by_file: dict[str, tuple[ImportReference, ...]] = {}
    diagnostics: list[Diagnostic] = []
    parse_errors: dict[str, Diagnostic] = {}
    excluded_files: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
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
                # Defensive: a path that resolves outside the target is never scanned.
                continue
            rel_path = normalize_rel_path(rel_path)
            if resolver.is_excluded(rel_path):
                excluded_files.append(rel_path)
                continue
            if exclude and matches_any(rel_path, exclude):
                excluded_files.append(rel_path)
                continue
            if include and not matches_any(rel_path, include):
                continue
            adapter = adapter_registry.adapter_for(rel_path)
            if adapter is None:
                continue
            try:
                source = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                diagnostic = Diagnostic(
                    code=DiagnosticCode.PARSE_ERROR,
                    severity=Severity.WARNING,
                    message=f"Failed to read source file '{rel_path}': {exc}",
                    resource=Resource(path=rel_path),
                    evidence={"language": adapter.name},
                )
                diagnostics.append(diagnostic)
                parse_errors[rel_path] = diagnostic
                continue
            try:
                refs = adapter.extract(source, rel_path)
            except ImportParseError as exc:
                diagnostic = Diagnostic(
                    code=DiagnosticCode.PARSE_ERROR,
                    severity=Severity.WARNING,
                    message=f"Failed to parse source file '{rel_path}' ({adapter.name}): {exc.message}",
                    resource=Resource(path=rel_path, line=exc.line),
                    evidence={"language": adapter.name},
                )
                diagnostics.append(diagnostic)
                parse_errors[rel_path] = diagnostic
                continue
            files.append(rel_path)
            imports_by_file[rel_path] = tuple(refs)

    return SourceScan(
        root=root,
        files=tuple(files),
        imports_by_file=imports_by_file,
        diagnostics=tuple(diagnostics),
        parse_errors=parse_errors,
        excluded_files=tuple(excluded_files),
    )
