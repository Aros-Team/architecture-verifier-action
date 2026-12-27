"""Parse annotation markers from extracted comments and associate them with tests.

Association rule (documented in ``docs/annotations.md``):

* A ``@architecture-rule`` annotation is associated with a recognized test
  declaration when it appears in a whole-line comment in the contiguous block
  of blank lines and whole-line comments directly above the test's declaration
  header (including decorators/attributes). Whole-line comments between
  decorators/attributes and the declaration itself are part of the block too.
* Any non-blank, non-comment source line ends the block: an annotation above a
  non-test declaration, at the top/end of a file without a following test, or
  in an inline comment is not attached to any test (``NOT_A_TEST``).
* All rule markers in the attached block apply to that test. Multiple distinct
  rules are allowed; repeating a rule on the same test or mapping it to more
  than one test is a duplicate (handled when results from files are merged).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from architecture_verifier.annotations.base import Comment, TestDeclaration
from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.identification.annotations import AnnotationValue, SourceAnnotations

RULE_ID_PATTERN = r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$"
MODEL_ID_PATTERN = r"^[a-z][a-z0-9-]*$"
_RULE_ID_RE = re.compile(RULE_ID_PATTERN)
_MODEL_ID_RE = re.compile(MODEL_ID_PATTERN)
_MARKER_RE = re.compile(r"@architecture-([A-Za-z0-9_-]+)")
_LEADING_STAR_RE = re.compile(r"^\s*\*+\s?")


@dataclass(frozen=True)
class RuleAnnotationAssociation:
    """A valid, syntactically correct rule annotation attached to a test."""

    rule_id: str
    file: str
    line: int
    test: TestDeclaration

    def occurrence(self) -> dict[str, object]:
        return {
            "file": self.file,
            "line": self.line,
            "test_identity": self.test.identity,
            "test_name": self.test.name,
        }


@dataclass(frozen=True)
class AnnotationIssue:
    """A rule-annotation problem attributable to a specific rule ID."""

    rule_id: str
    code: DiagnosticCode
    message: str
    file: str
    line: int
    test_identity: str | None = None


@dataclass(frozen=True)
class _Marker:
    raw_kind: str
    kind: str  # "rule" | "module" | "layer" | "unknown"
    token: str | None
    line: int
    raw_text: str


@dataclass
class ParsedFileAnnotations:
    """Annotation parsing output for one source file."""

    source_annotations: SourceAnnotations = field(default_factory=SourceAnnotations.empty)
    associations: list[RuleAnnotationAssociation] = field(default_factory=list)
    issues: list[AnnotationIssue] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)


def _markers_in_comment(comment: Comment, file: str) -> list[_Marker]:
    markers: list[_Marker] = []
    text_lines = comment.text.splitlines() or [""]
    for offset, raw_line in enumerate(text_lines):
        line_no = comment.start_line + offset
        line_text = _LEADING_STAR_RE.sub("", raw_line)
        for match in _MARKER_RE.finditer(line_text):
            raw_kind = match.group(1)
            rest = line_text[match.end() :].strip()
            token = rest.split(None, 1)[0] if rest else None
            kind = raw_kind if raw_kind in ("rule", "module", "layer") else "unknown"
            markers.append(
                _Marker(
                    raw_kind=raw_kind,
                    kind=kind,
                    token=token,
                    line=line_no,
                    raw_text=match.group(0),
                )
            )
    return markers


def _diagnostic(
    code: DiagnosticCode,
    message: str,
    *,
    file: str,
    line: int,
    evidence: dict[str, object] | None = None,
) -> Diagnostic:
    return Diagnostic(
        code=code,
        severity=Severity.WARNING,
        message=message,
        resource=Resource(path=file, line=line),
        evidence=evidence or {},
    )


def _attached_comment_map(
    comments: list[Comment],
    tests: list[TestDeclaration],
    source_lines: list[str],
) -> dict[int, TestDeclaration]:
    """Map comment index -> test declaration for comments in a test's block."""
    comment_only_lines: set[int] = set()
    for comment in comments:
        if not comment.whole_line:
            continue
        for line_no in range(comment.start_line, comment.end_line + 1):
            comment_only_lines.add(line_no)

    def gap_allowed(line_no: int) -> bool:
        if line_no < 1 or line_no > len(source_lines):
            return False
        if line_no in comment_only_lines:
            return True
        return source_lines[line_no - 1].strip() == ""

    attached: dict[int, TestDeclaration] = {}
    for test in sorted(tests, key=lambda item: (item.header_line, item.line)):
        cursor = test.header_line - 1
        while cursor >= 1 and gap_allowed(cursor):
            cursor -= 1
        block_start = cursor + 1
        for index, comment in enumerate(comments):
            if index in attached or not comment.whole_line:
                continue
            if block_start <= comment.start_line < test.line:
                attached[index] = test
    return attached


def parse_file_annotations(
    file: str,
    source_lines: list[str],
    comments: tuple[Comment, ...],
    tests: tuple[TestDeclaration, ...],
    known_rule_ids: frozenset[str],
) -> ParsedFileAnnotations:
    """Parse all markers in ``comments`` and associate rule markers with tests."""
    result = ParsedFileAnnotations()
    comments_list = list(comments)
    tests_list = list(tests)
    attached_map = _attached_comment_map(comments_list, tests_list, source_lines)

    module_values: list[AnnotationValue] = []
    layer_values: list[AnnotationValue] = []

    for comment_index, comment in enumerate(comments_list):
        attached_test = attached_map.get(comment_index)
        for marker in _markers_in_comment(comment, file):
            if marker.kind == "module" or marker.kind == "layer":
                value = marker.token or ""
                # Invalid syntax or unknown IDs are diagnosed by the
                # IdentificationResolver (INVALID_ANNOTATION) and also make
                # the dimension conflict so rules never pass silently.
                annotation_value = AnnotationValue(value=value, line=marker.line)
                if marker.kind == "module":
                    module_values.append(annotation_value)
                    dimension = "module"
                else:
                    layer_values.append(annotation_value)
                    dimension = "layer"
                if value == "" or _MODEL_ID_RE.match(value) is None:
                    result.diagnostics.append(
                        _diagnostic(
                            DiagnosticCode.INVALID_ANNOTATION,
                            f"Malformed @architecture-{dimension} annotation: expected a {dimension} id",
                            file=file,
                            line=marker.line,
                            evidence={
                                "annotation": f"architecture-{dimension}",
                                "value": value,
                                "raw": marker.raw_text,
                            },
                        )
                    )
                continue

            if marker.kind == "unknown":
                result.diagnostics.append(
                    _diagnostic(
                        DiagnosticCode.INVALID_ANNOTATION,
                        f"Unknown architecture annotation '@architecture-{marker.raw_kind}'",
                        file=file,
                        line=marker.line,
                        evidence={
                            "annotation": f"architecture-{marker.raw_kind}",
                            "value": marker.token,
                            "raw": marker.raw_text,
                        },
                    )
                )
                continue

            # @architecture-rule
            token = marker.token
            if token is None or _RULE_ID_RE.match(token) is None:
                result.diagnostics.append(
                    _diagnostic(
                        DiagnosticCode.INVALID_ANNOTATION,
                        (
                            "Malformed @architecture-rule annotation: expected a rule ID matching "
                            "<PREFIX>-<NUMBER> (for example EXAMPLE-ARCH-002)"
                        ),
                        file=file,
                        line=marker.line,
                        evidence={
                            "annotation": "architecture-rule",
                            "value": token,
                            "raw": marker.raw_text,
                        },
                    )
                )
                continue

            rule_id = token
            known = rule_id in known_rule_ids
            if attached_test is None:
                message = (
                    f"Annotation '@architecture-rule {rule_id}' is not directly attached to a recognized "
                    "test declaration"
                )
                evidence: dict[str, object] = {
                    "rule_id": rule_id,
                    "annotation": "architecture-rule",
                    "line": marker.line,
                }
                result.diagnostics.append(
                    _diagnostic(
                        DiagnosticCode.NOT_A_TEST,
                        message,
                        file=file,
                        line=marker.line,
                        evidence=evidence,
                    )
                )
                result.issues.append(
                    AnnotationIssue(
                        rule_id=rule_id,
                        code=DiagnosticCode.NOT_A_TEST,
                        message=message,
                        file=file,
                        line=marker.line,
                    )
                )
            if not known:
                message = f"Annotation references unknown rule ID '{rule_id}' (not defined in policies.yaml)"
                result.diagnostics.append(
                    _diagnostic(
                        DiagnosticCode.UNKNOWN_RULE,
                        message,
                        file=file,
                        line=marker.line,
                        evidence={"rule_id": rule_id, "annotation": "architecture-rule"},
                    )
                )
                result.issues.append(
                    AnnotationIssue(
                        rule_id=rule_id,
                        code=DiagnosticCode.UNKNOWN_RULE,
                        message=message,
                        file=file,
                        line=marker.line,
                        test_identity=attached_test.identity if attached_test is not None else None,
                    )
                )
                continue
            if attached_test is not None:
                result.associations.append(
                    RuleAnnotationAssociation(
                        rule_id=rule_id,
                        file=file,
                        line=marker.line,
                        test=attached_test,
                    )
                )

    result.source_annotations = SourceAnnotations(modules=tuple(module_values), layers=tuple(layer_values))
    return result
