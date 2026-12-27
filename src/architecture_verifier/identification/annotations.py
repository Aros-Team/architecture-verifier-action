"""Extension point for file-level source annotations.

Phase 1 ships the interface plus an empty provider and a static provider for
tests. Phase 2 (test annotations / source scanning) supplies a real
``AnnotationSource`` that strips comments/strings language-aware and extracts
``@architecture-module <id>`` / ``@architecture-layer <id>`` from target files.

Paths passed to ``annotations_for`` are target-relative POSIX paths.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from architecture_verifier.identification.globs import normalize_rel_path


@dataclass(frozen=True)
class AnnotationValue:
    """One annotation occurrence in a source file."""

    value: str
    line: int | None = None


@dataclass(frozen=True)
class SourceAnnotations:
    """All file-level identification annotations found in one source file."""

    modules: tuple[AnnotationValue, ...] = ()
    layers: tuple[AnnotationValue, ...] = ()

    @classmethod
    def empty(cls) -> SourceAnnotations:
        return cls()


class AnnotationSource(Protocol):
    """Supplies file-level identification annotations for target files."""

    def annotations_for(self, path: str) -> SourceAnnotations:
        """Return annotations for ``path`` (target-relative POSIX path)."""
        ...


class EmptyAnnotationSource:
    """Phase 1 default: no annotations are discovered."""

    def annotations_for(self, path: str) -> SourceAnnotations:
        return SourceAnnotations.empty()


class StaticAnnotationSource:
    """In-memory annotation source (tests and programmatic callers)."""

    def __init__(self, annotations: Mapping[str, SourceAnnotations] | None = None) -> None:
        self._annotations: dict[str, SourceAnnotations] = {
            normalize_rel_path(path): value for path, value in (annotations or {}).items()
        }

    def annotations_for(self, path: str) -> SourceAnnotations:
        return self._annotations.get(normalize_rel_path(path), SourceAnnotations.empty())
