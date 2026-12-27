"""Language-aware source annotation adapters and target scanning."""

from architecture_verifier.annotations.base import (
    AnnotationAdapter,
    AnnotationFileScan,
    AnnotationParseError,
    Comment,
    TestDeclaration,
)
from architecture_verifier.annotations.extract import (
    RULE_ID_PATTERN,
    AnnotationIssue,
    ParsedFileAnnotations,
    RuleAnnotationAssociation,
    parse_file_annotations,
)
from architecture_verifier.annotations.registry import AnnotationAdapterRegistry, default_annotation_adapters
from architecture_verifier.annotations.source import FileAnnotationSource, RuleAnnotationScanResult

__all__ = [
    "AnnotationAdapter",
    "AnnotationAdapterRegistry",
    "AnnotationFileScan",
    "AnnotationIssue",
    "AnnotationParseError",
    "Comment",
    "FileAnnotationSource",
    "ParsedFileAnnotations",
    "RULE_ID_PATTERN",
    "RuleAnnotationAssociation",
    "RuleAnnotationScanResult",
    "TestDeclaration",
    "default_annotation_adapters",
    "parse_file_annotations",
]
