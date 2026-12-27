"""Language-aware source annotation model.

Language adapters are responsible only for lexical/structural extraction:

* comments (with delimiters removed, correct string/comment handling), and
* recognized test declarations (framework-specific, with decorator/attribute
  header start lines).

Marker parsing, association with tests, and diagnostics live in
:mod:`architecture_verifier.annotations.extract` and are language independent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class AnnotationParseError(Exception):
    """Raised by an annotation adapter when source cannot be tokenized/parsed."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass(frozen=True)
class Comment:
    """A source comment.

    ``text`` has comment delimiters removed. ``whole_line`` is True when only
    whitespace precedes the comment on its first line (used by the association
    rule: annotation blocks must be whole-line comments directly before a test).
    """

    text: str
    start_line: int
    end_line: int
    whole_line: bool = True


@dataclass(frozen=True)
class TestDeclaration:
    """A recognized test declaration extracted by a language adapter."""

    __test__ = False  # Prevent pytest from collecting this dataclass as a test.

    file: str
    line: int
    header_line: int
    name: str
    identity: str
    language: str
    framework: str
    suite: tuple[str, ...] = ()
    class_name: str | None = None
    full_name: str | None = None

    def to_evidence(self) -> dict[str, object]:
        data: dict[str, object] = {
            "file": self.file,
            "line": self.line,
            "name": self.name,
            "identity": self.identity,
            "language": self.language,
            "framework_hint": self.framework,
            "suite": list(self.suite),
        }
        if self.class_name:
            data["class_name"] = self.class_name
        if self.full_name:
            data["full_name"] = self.full_name
        return data


@dataclass(frozen=True)
class AnnotationFileScan:
    """Comments and test declarations extracted from one source file."""

    comments: tuple[Comment, ...] = ()
    tests: tuple[TestDeclaration, ...] = ()


class AnnotationAdapter(Protocol):
    """Language-aware extractor of comments and recognized test declarations."""

    name: str
    extensions: frozenset[str]

    def extract(self, source: str, path: str) -> AnnotationFileScan:
        """Extract comments/tests from ``source``; never execute source."""
        ...
