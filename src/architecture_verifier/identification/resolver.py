"""Resolve files and imports to model modules/layers.

Resolution combines identification conventions (path globs and import
prefixes) with optional file-level annotations supplied by an
:class:`~architecture_verifier.identification.annotations.AnnotationSource`.
Conflicts never silently pick a winner: they produce an
``IDENTIFICATION_CONFLICT`` diagnostic and mark the affected dimension as
conflicting so inspectors return ``NOT_VERIFIABLE`` instead of ``PASS``.

Import target resolution order:

* Relative imports (Python relative imports, JS/TS ``./``/``../``, Rust
  ``self::``/``super::``/``mod``) resolve against the target filesystem using
  language extension rules; if no file exists, lexical path conventions are
  applied to the normalized candidate path.
* Absolute imports are matched against ``import_prefixes`` (longest prefix
  wins; equal-specificity matches from different IDs are ambiguous). For
  Python and Java dotted targets, the resolver also tries to locate the target
  file under source roots inferred from convention path prefixes, and merges
  file-based identification with prefix-based identification; disagreement is
  reported as ``IDENTIFICATION_CONFLICT``.
* If an import resolves to a module but no layer, the module's layer from
  ``modules.yaml`` is used as the target layer.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.identification.annotations import (
    AnnotationSource,
    EmptyAnnotationSource,
    SourceAnnotations,
)
from architecture_verifier.identification.globs import matches_any, normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportReference
from architecture_verifier.model.architecture import IdentificationConventions, MappingConventions

_PREFIX_BOUNDARY_CHARS = frozenset("./:")
_DOTTED_TARGET_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")

_EXTENSION_CANDIDATES: dict[str, tuple[str, ...]] = {
    "python": (".py", ".pyi"),
    "javascript": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".json"),
    "typescript": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".json"),
    "java": (".java",),
    "rust": (".rs",),
}

_JS_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs")


@dataclass(frozen=True)
class FileIdentification:
    """Identification of one target file.

    ``module_candidates`` / ``layer_candidates`` list every known model ID
    suggested by conventions or annotations for the file, even when they
    conflict. When a dimension conflicts, ``module_id`` / ``layer_id`` is
    ``None``.
    """

    path: str
    module_id: str | None = None
    layer_id: str | None = None
    module_candidates: frozenset[str] = frozenset()
    layer_candidates: frozenset[str] = frozenset()
    module_conflict: bool = False
    layer_conflict: bool = False


@dataclass(frozen=True)
class ImportResolution:
    """Resolved identity of an import target."""

    target_path: str | None = None
    module_id: str | None = None
    layer_id: str | None = None
    module_candidates: frozenset[str] = frozenset()
    layer_candidates: frozenset[str] = frozenset()
    module_conflict: bool = False
    layer_conflict: bool = False


@dataclass(frozen=True)
class _AbsoluteLookup:
    existing_files: tuple[str, ...] = ()
    lexical_module_ids: frozenset[str] = frozenset()
    lexical_layer_ids: frozenset[str] = frozenset()


def prefix_matches(target: str, prefix: str) -> bool:
    """Return True when ``target`` starts with ``prefix`` on a token boundary.

    ``prefix`` must match the whole target or be followed by ``.``, ``/`` or
    ``:`` (covering Python/Java package separators, JS path separators and Rust
    ``::``). This prevents ``orders`` from matching ``orders2`` while still
    matching ``orders.service``, ``@/modules/orders/api`` and
    ``crate::orders::service``.
    """
    if not prefix:
        return False
    if target == prefix:
        return True
    if not target.startswith(prefix):
        return False
    if prefix[-1] in _PREFIX_BOUNDARY_CHARS:
        return True
    return target[len(prefix)] in _PREFIX_BOUNDARY_CHARS


class IdentificationResolver:
    """Resolve target files and imports to model IDs, collecting diagnostics."""

    def __init__(
        self,
        conventions: IdentificationConventions,
        target_root: Path,
        *,
        known_module_ids: Iterable[str],
        known_layer_ids: Iterable[str],
        annotations: AnnotationSource | None = None,
        module_layers: Mapping[str, str] | None = None,
    ) -> None:
        self._conventions = conventions
        self._target_root = target_root
        self._root_resolved = target_root.resolve()
        self._known_modules = frozenset(known_module_ids)
        self._known_layers = frozenset(known_layer_ids)
        self._annotations: AnnotationSource = annotations or EmptyAnnotationSource()
        self._module_layers: dict[str, str] = dict(module_layers or {})
        self._file_cache: dict[str, FileIdentification] = {}
        self._diagnostics: dict[str, Diagnostic] = {}
        self._absolute_cache: dict[tuple[str, str], _AbsoluteLookup] = {}
        self._source_roots = _derive_source_roots(conventions, target_root)

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------
    def diagnostics(self) -> list[Diagnostic]:
        return list(self._diagnostics.values())

    def _record(self, diagnostic: Diagnostic) -> None:
        self._diagnostics.setdefault(diagnostic.dedup_key(), diagnostic)

    # ------------------------------------------------------------------
    # Exclusions and file identification
    # ------------------------------------------------------------------
    def is_excluded(self, rel_path: str) -> bool:
        return matches_any(normalize_rel_path(rel_path), self._conventions.exclude)

    def identify(self, rel_path: str) -> FileIdentification:
        path = normalize_rel_path(rel_path)
        cached = self._file_cache.get(path)
        if cached is not None:
            return cached

        source_annotations = self._annotations.annotations_for(path)
        module_id, module_candidates, module_conflict = self._identify_dimension(
            path=path,
            dimension="module",
            conventions=self._conventions.modules,
            known_ids=self._known_modules,
            annotations=source_annotations,
        )
        layer_id, layer_candidates, layer_conflict = self._identify_dimension(
            path=path,
            dimension="layer",
            conventions=self._conventions.layers,
            known_ids=self._known_layers,
            annotations=source_annotations,
        )
        result = FileIdentification(
            path=path,
            module_id=module_id,
            layer_id=layer_id,
            module_candidates=module_candidates,
            layer_candidates=layer_candidates,
            module_conflict=module_conflict,
            layer_conflict=layer_conflict,
        )
        self._file_cache[path] = result
        return result

    def _identify_dimension(
        self,
        *,
        path: str,
        dimension: str,
        conventions: Mapping[str, MappingConventions],
        known_ids: frozenset[str],
        annotations: SourceAnnotations,
    ) -> tuple[str | None, frozenset[str], bool]:
        convention_candidates = self._convention_ids_for_path(path, conventions)
        values = annotations.modules if dimension == "module" else annotations.layers
        annotation_ids: set[str] = set()
        invalid_values: list[str] = []
        for annotation in values:
            if annotation.value in known_ids:
                annotation_ids.add(annotation.value)
            else:
                invalid_values.append(annotation.value)
                self._record(
                    Diagnostic(
                        code=DiagnosticCode.INVALID_ANNOTATION,
                        severity=Severity.WARNING,
                        message=(
                            f"Unknown {dimension} id '{annotation.value}' in identifier annotation "
                            f"for '{path}'"
                        ),
                        resource=Resource(path=path, line=annotation.line),
                        evidence={
                            "annotation": f"architecture-{dimension}",
                            "value": annotation.value,
                            "dimension": dimension,
                        },
                    )
                )

        all_candidates = set(convention_candidates) | annotation_ids
        multiple_annotations = len(values) > 1
        conflict = (
            len(convention_candidates) > 1
            or multiple_annotations
            or bool(invalid_values)
            or len(all_candidates) > 1
        )
        if conflict:
            self._record(
                Diagnostic(
                    code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                    severity=Severity.WARNING,
                    message=(
                        f"Conflicting {dimension} identification for '{path}': "
                        f"conventions={sorted(convention_candidates)}, "
                        f"annotations={[value.value for value in values]}"
                    ),
                    resource=Resource(path=path),
                    evidence={
                        "dimension": dimension,
                        "conventions": sorted(convention_candidates),
                        "annotations": [
                            {"value": value.value, "line": value.line} for value in values
                        ],
                        "invalid_annotations": invalid_values,
                    },
                )
            )
            return None, frozenset(all_candidates), True
        if len(all_candidates) == 1:
            return next(iter(all_candidates)), frozenset(all_candidates), False
        return None, frozenset(), False

    @staticmethod
    def _convention_ids_for_path(path: str, conventions: Mapping[str, MappingConventions]) -> set[str]:
        matched: set[str] = set()
        for entity_id, mapping in conventions.items():
            if matches_any(path, mapping.paths):
                matched.add(entity_id)
        return matched

    # ------------------------------------------------------------------
    # Import resolution
    # ------------------------------------------------------------------
    def resolve_import(self, ref: ImportReference) -> ImportResolution:
        if ref.relative:
            resolution = self._resolve_relative(ref)
        else:
            resolution = self._resolve_absolute(ref)
        return self._apply_layer_fallback(resolution)

    def _apply_layer_fallback(self, resolution: ImportResolution) -> ImportResolution:
        if resolution.layer_id is not None or resolution.layer_conflict or resolution.module_id is None:
            return resolution
        model_layer = self._module_layers.get(resolution.module_id)
        if model_layer is None:
            return resolution
        candidates = resolution.layer_candidates | {model_layer}
        return ImportResolution(
            target_path=resolution.target_path,
            module_id=resolution.module_id,
            layer_id=model_layer,
            module_candidates=resolution.module_candidates,
            layer_candidates=candidates,
            module_conflict=resolution.module_conflict,
            layer_conflict=False,
        )

    def _resolve_absolute(self, ref: ImportReference) -> ImportResolution:
        prefix_module_ids = self._match_prefix_ids(ref.target, self._conventions.modules)
        prefix_layer_ids = self._match_prefix_ids(ref.target, self._conventions.layers)
        prefix_module_id, prefix_module_conflict = self._pick_prefix_id(
            ref=ref, dimension="module", ids=prefix_module_ids, target=ref.target
        )
        prefix_layer_id, prefix_layer_conflict = self._pick_prefix_id(
            ref=ref, dimension="layer", ids=prefix_layer_ids, target=ref.target
        )

        lookup = self._lookup_absolute(ref)
        target_path: str | None = None
        path_module_id: str | None = None
        path_layer_id: str | None = None
        path_module_candidates: frozenset[str] = frozenset()
        path_layer_candidates: frozenset[str] = frozenset()
        path_module_conflict = False
        path_layer_conflict = False

        if len(lookup.existing_files) > 1:
            self._record(
                Diagnostic(
                    code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                    severity=Severity.WARNING,
                    message=(
                        f"Ambiguous target file for import '{ref.target}' in '{ref.file}': "
                        f"candidates {list(lookup.existing_files)}"
                    ),
                    resource=Resource(path=ref.file, line=ref.line),
                    evidence={
                        "dimension": "target_file",
                        "import": ref.target,
                        "candidates": list(lookup.existing_files),
                    },
                )
            )
            path_module_conflict = True
            path_layer_conflict = True
        elif len(lookup.existing_files) == 1:
            target_path = lookup.existing_files[0]
            ident = self.identify(target_path)
            path_module_id = ident.module_id
            path_layer_id = ident.layer_id
            path_module_candidates = ident.module_candidates
            path_layer_candidates = ident.layer_candidates
            path_module_conflict = ident.module_conflict
            path_layer_conflict = ident.layer_conflict
        else:
            path_module_id, path_module_conflict = self._pick_lexical_ids(
                ref=ref, dimension="module", ids=lookup.lexical_module_ids
            )
            path_layer_id, path_layer_conflict = self._pick_lexical_ids(
                ref=ref, dimension="layer", ids=lookup.lexical_layer_ids
            )
            path_module_candidates = lookup.lexical_module_ids
            path_layer_candidates = lookup.lexical_layer_ids

        module_id, module_candidates, module_conflict = self._merge_dimension(
            ref=ref,
            dimension="module",
            prefix_id=prefix_module_id,
            prefix_candidates=prefix_module_ids,
            prefix_conflict=prefix_module_conflict,
            path_id=path_module_id,
            path_candidates=path_module_candidates,
            path_conflict=path_module_conflict,
            target_path=target_path,
        )
        layer_id, layer_candidates, layer_conflict = self._merge_dimension(
            ref=ref,
            dimension="layer",
            prefix_id=prefix_layer_id,
            prefix_candidates=prefix_layer_ids,
            prefix_conflict=prefix_layer_conflict,
            path_id=path_layer_id,
            path_candidates=path_layer_candidates,
            path_conflict=path_layer_conflict,
            target_path=target_path,
        )
        return ImportResolution(
            target_path=target_path,
            module_id=module_id,
            layer_id=layer_id,
            module_candidates=module_candidates,
            layer_candidates=layer_candidates,
            module_conflict=module_conflict,
            layer_conflict=layer_conflict,
        )

    def _merge_dimension(
        self,
        *,
        ref: ImportReference,
        dimension: str,
        prefix_id: str | None,
        prefix_candidates: frozenset[str],
        prefix_conflict: bool,
        path_id: str | None,
        path_candidates: frozenset[str],
        path_conflict: bool,
        target_path: str | None,
    ) -> tuple[str | None, frozenset[str], bool]:
        candidates = set(prefix_candidates) | set(path_candidates)
        if prefix_id is not None:
            candidates.add(prefix_id)
        if path_id is not None:
            candidates.add(path_id)
        if prefix_conflict or path_conflict:
            return None, frozenset(candidates), True
        if prefix_id is not None and path_id is not None and prefix_id != path_id:
            self._record(
                Diagnostic(
                    code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                    severity=Severity.WARNING,
                    message=(
                        f"Conflicting {dimension} identification for import '{ref.target}' in '{ref.file}': "
                        f"import_prefixes -> '{prefix_id}', resolved target -> '{path_id}'"
                    ),
                    resource=Resource(path=ref.file, line=ref.line),
                    evidence={
                        "dimension": dimension,
                        "import": ref.target,
                        "prefix_id": prefix_id,
                        "path_id": path_id,
                        "target_file": target_path,
                    },
                )
            )
            return None, frozenset(candidates), True
        resolved = prefix_id if prefix_id is not None else path_id
        return resolved, frozenset(candidates), False

    @staticmethod
    def _match_prefix_ids(target: str, conventions: Mapping[str, MappingConventions]) -> frozenset[str]:
        best_length = -1
        best_ids: set[str] = set()
        for entity_id, mapping in conventions.items():
            for prefix in mapping.import_prefixes:
                if not prefix_matches(target, prefix):
                    continue
                prefix_length = len(prefix)
                if prefix_length > best_length:
                    best_length = prefix_length
                    best_ids = {entity_id}
                elif prefix_length == best_length:
                    best_ids.add(entity_id)
        return frozenset(best_ids)

    def _pick_prefix_id(
        self, *, ref: ImportReference, dimension: str, ids: frozenset[str], target: str
    ) -> tuple[str | None, bool]:
        if not ids:
            return None, False
        if len(ids) == 1:
            return next(iter(ids)), False
        sorted_ids = sorted(ids)
        self._record(
            Diagnostic(
                code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                severity=Severity.WARNING,
                message=(
                    f"Ambiguous {dimension} identification for import '{ref.target}' in '{ref.file}': "
                    f"matches {dimension}s {sorted_ids} via import_prefixes of equal specificity"
                ),
                resource=Resource(path=ref.file, line=ref.line),
                evidence={
                    "dimension": dimension,
                    "import": target,
                    "candidates": sorted_ids,
                },
            )
        )
        return None, True

    def _pick_lexical_ids(
        self, *, ref: ImportReference, dimension: str, ids: frozenset[str]
    ) -> tuple[str | None, bool]:
        if not ids:
            return None, False
        if len(ids) == 1:
            return next(iter(ids)), False
        sorted_ids = sorted(ids)
        self._record(
            Diagnostic(
                code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                severity=Severity.WARNING,
                message=(
                    f"Ambiguous {dimension} identification for absolute import '{ref.target}' in "
                    f"'{ref.file}': path conventions match {dimension}s {sorted_ids}"
                ),
                resource=Resource(path=ref.file, line=ref.line),
                evidence={
                    "dimension": dimension,
                    "import": ref.target,
                    "candidates": sorted_ids,
                },
            )
        )
        return None, True

    def _lookup_absolute(self, ref: ImportReference) -> _AbsoluteLookup:
        cache_key = (ref.language, ref.target)
        cached = self._absolute_cache.get(cache_key)
        if cached is not None:
            return cached
        bases = self._absolute_candidate_bases(ref)
        lookup = _AbsoluteLookup()
        if bases:
            extensions = (".py", ".pyi") if ref.language == "python" else (".java",) if ref.language == "java" else ()
            existing: list[str] = []
            seen: set[str] = set()
            for base in bases:
                candidates: list[str] = []
                if ref.language == "python":
                    candidates.extend(base + ext for ext in extensions)
                    candidates.extend(f"{base}/__init__{ext}" for ext in extensions)
                elif ref.language == "java":
                    candidates.append(base + ".java")
                for candidate in candidates:
                    found = self._existing_file(candidate)
                    if found is not None and found not in seen:
                        seen.add(found)
                        existing.append(found)
            if existing:
                lookup = _AbsoluteLookup(existing_files=tuple(sorted(existing)))
            elif ref.language in ("python", "java"):
                # Lexical attribution for non-existing files only uses the literal
                # dotted path as a target-relative path (e.g. ``src.notifications.x``
                # -> ``src/notifications/x``). Adding inferred source roots here
                # would produce false matches such as ``src/catalog/application/jobs``.
                relative = ref.target.replace(".", "/")
                lexical_paths = (
                    relative,
                    f"{relative}/__init__.py",
                    f"{relative}.py",
                    f"{relative}.java",
                )
                module_ids: set[str] = set()
                layer_ids: set[str] = set()
                for candidate in lexical_paths:
                    module_ids |= self._convention_ids_for_path(candidate, self._conventions.modules)
                    layer_ids |= self._convention_ids_for_path(candidate, self._conventions.layers)
                lookup = _AbsoluteLookup(
                    lexical_module_ids=frozenset(module_ids),
                    lexical_layer_ids=frozenset(layer_ids),
                )
        self._absolute_cache[cache_key] = lookup
        return lookup

    def _absolute_candidate_bases(self, ref: ImportReference) -> list[str]:
        if ref.language not in ("python", "java"):
            return []
        if not _DOTTED_TARGET_RE.match(ref.target):
            return []
        relative = ref.target.replace(".", "/")
        bases: list[str] = []
        for root in self._source_roots:
            if root and not (self._target_root / root).is_dir():
                continue
            combined = f"{root}/{relative}" if root else relative
            if combined not in bases:
                bases.append(combined)
        return bases

    def _resolve_relative(self, ref: ImportReference) -> ImportResolution:
        base = ref.relative_base
        if base is None:
            return ImportResolution()
        base = _normalize_relative_base(base)
        if base is None:
            return ImportResolution()

        target_path = self._find_relative_file(base, ref.language)
        if target_path is None and ref.fallback_base:
            fallback = _normalize_relative_base(ref.fallback_base)
            if fallback is not None:
                target_path = self._find_relative_file(fallback, ref.language)

        if target_path is not None:
            ident = self.identify(target_path)
            return ImportResolution(
                target_path=target_path,
                module_id=ident.module_id,
                layer_id=ident.layer_id,
                module_candidates=ident.module_candidates,
                layer_candidates=ident.layer_candidates,
                module_conflict=ident.module_conflict,
                layer_conflict=ident.layer_conflict,
            )

        # The target file does not exist on disk (for example excluded or
        # generated code). Fall back to lexical path conventions so a relative
        # import into a conventionally-mapped directory is still attributed.
        lexical_paths = (base, f"{base}/__init__.py", f"{base}.py")
        module_ids = self._convention_ids_for_lexical(lexical_paths, self._conventions.modules)
        layer_ids = self._convention_ids_for_lexical(lexical_paths, self._conventions.layers)
        module_id, module_conflict = self._pick_relative_lexical(
            ref=ref, dimension="module", ids=module_ids, target=base
        )
        layer_id, layer_conflict = self._pick_relative_lexical(
            ref=ref, dimension="layer", ids=layer_ids, target=base
        )
        return ImportResolution(
            module_id=module_id,
            layer_id=layer_id,
            module_candidates=module_ids,
            layer_candidates=layer_ids,
            module_conflict=module_conflict,
            layer_conflict=layer_conflict,
        )

    def _convention_ids_for_lexical(
        self, paths: tuple[str, ...], conventions: Mapping[str, MappingConventions]
    ) -> frozenset[str]:
        matched: set[str] = set()
        for candidate in paths:
            matched |= self._convention_ids_for_path(candidate, conventions)
        return frozenset(matched)

    def _pick_relative_lexical(
        self, *, ref: ImportReference, dimension: str, ids: frozenset[str], target: str
    ) -> tuple[str | None, bool]:
        if not ids:
            return None, False
        if len(ids) == 1:
            return next(iter(ids)), False
        sorted_ids = sorted(ids)
        self._record(
            Diagnostic(
                code=DiagnosticCode.IDENTIFICATION_CONFLICT,
                severity=Severity.WARNING,
                message=(
                    f"Ambiguous {dimension} identification for relative import '{ref.target}' in "
                    f"'{ref.file}': candidate path '{target}' matches {dimension}s {sorted_ids}"
                ),
                resource=Resource(path=ref.file, line=ref.line),
                evidence={
                    "dimension": dimension,
                    "import": target,
                    "candidates": sorted_ids,
                },
            )
        )
        return None, True

    def _find_relative_file(self, base: str, language: str) -> str | None:
        for candidate in _file_candidates(base, language):
            existing = self._existing_file(candidate)
            if existing is not None:
                return existing
        return None

    def _existing_file(self, rel_path: str) -> str | None:
        normalized = posixpath.normpath(rel_path)
        if normalized in (".", "..") or normalized.startswith("../") or normalized.startswith("/"):
            return None
        candidate = self._target_root / normalized
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            return None
        if resolved != self._root_resolved and self._root_resolved not in resolved.parents:
            return None
        if resolved.is_file():
            return normalized
        return None


def _derive_source_roots(conventions: IdentificationConventions, target_root: Path) -> tuple[str, ...]:
    """Infer likely source roots from literal prefixes of convention path globs."""
    roots: set[str] = {""}
    mappings = list(conventions.modules.values()) + list(conventions.layers.values())
    for mapping in mappings:
        for pattern in mapping.paths:
            normalized = normalize_rel_path(pattern.strip())
            wildcard_positions = [pos for pos in (normalized.find("*"), normalized.find("?"), normalized.find("[")) if pos != -1]
            if wildcard_positions:
                literal = normalized[: min(wildcard_positions)]
                slash = literal.rfind("/")
                literal_dir = literal[:slash] if slash != -1 else ""
            else:
                literal_dir = posixpath.dirname(normalized)
            if literal_dir in ("", "."):
                continue
            parts = [part for part in literal_dir.split("/") if part and part != "."]
            for depth in range(1, len(parts) + 1):
                roots.add("/".join(parts[:depth]))
    root = target_root.resolve()
    existing = [entry for entry in roots if entry == "" or (root / entry).is_dir()]
    # Prefer deeper roots first so the most specific source layout is tried first.
    return tuple(sorted(existing, key=lambda item: (-item.count("/") if item else 1, item)))


def _normalize_relative_base(base: str) -> str | None:
    normalized = normalize_rel_path(base)
    if not normalized or normalized.startswith("/"):
        return None
    normalized = posixpath.normpath(normalized)
    if normalized in (".", "..") or normalized.startswith("../"):
        return None
    return normalized


def _file_candidates(base: str, language: str) -> list[str]:
    extensions = _EXTENSION_CANDIDATES.get(language)
    if extensions is None:
        return [base]
    candidates: list[str] = [base]
    if language == "python":
        candidates.extend(base + ext for ext in extensions)
        candidates.extend(f"{base}/__init__{ext}" for ext in extensions)
        return candidates
    if language in ("javascript", "typescript"):
        candidates.extend(base + ext for ext in extensions)
        for ext in _JS_EXTENSIONS:
            if base.endswith(ext):
                stem = base[: -len(ext)]
                ts_exts = (".ts", ".tsx", ".mts", ".cts") if language == "typescript" else (".ts", ".tsx")
                candidates.extend(stem + ts_ext for ts_ext in ts_exts)
        candidates.extend(f"{base}/index{ext}" for ext in extensions)
        return candidates
    candidates.extend(base + ext for ext in extensions)
    if language == "rust":
        candidates.append(f"{base}/mod.rs")
    return candidates
