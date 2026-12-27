"""File-level identification of model elements from conventions and source annotations."""

from architecture_verifier.identification.annotations import (
    AnnotationSource,
    AnnotationValue,
    EmptyAnnotationSource,
    SourceAnnotations,
    StaticAnnotationSource,
)
from architecture_verifier.identification.globs import compile_glob, match_glob, matches_any, normalize_rel_path
from architecture_verifier.identification.resolver import (
    FileIdentification,
    IdentificationResolver,
    ImportResolution,
)

__all__ = [
    "AnnotationSource",
    "AnnotationValue",
    "EmptyAnnotationSource",
    "FileIdentification",
    "IdentificationResolver",
    "ImportResolution",
    "SourceAnnotations",
    "StaticAnnotationSource",
    "compile_glob",
    "match_glob",
    "matches_any",
    "normalize_rel_path",
]
