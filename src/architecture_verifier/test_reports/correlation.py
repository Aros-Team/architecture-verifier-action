"""Correlate annotated source test declarations with normalized executions.

The correlation never assumes report names match raw source text blindly: it
matches the declaration's language-specific identity (file, suite/class,
normalized test name) and returns every matching execution. Zero matches and
multiple matches are reported explicitly; ambiguity is never resolved by
guessing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from architecture_verifier.annotations.base import TestDeclaration
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.test_reports.models import TestExecution

_PARAM_SUFFIX_RE = re.compile(r"\[.*\]$")


@dataclass
class CorrelationOutcome:
    """Result of matching one annotated test against all executions."""

    matches: list[TestExecution] = field(default_factory=list)
    match_details: list[dict[str, object]] = field(default_factory=list)
    reason: str | None = None  # None (unique), "not_found", "ambiguous"


def _detail(method: str, execution: TestExecution) -> dict[str, object]:
    detail: dict[str, object] = {
        "method": method,
        "report": execution.report_path,
        "framework": execution.framework,
        "name": execution.name,
        "status": str(execution.status),
    }
    if execution.file_path is not None:
        detail["file"] = execution.file_path
    if execution.classname is not None:
        detail["classname"] = execution.classname
    if execution.suite:
        detail["suite"] = list(execution.suite)
    if execution.full_name is not None:
        detail["full_name"] = execution.full_name
    return detail


def _match_python(declaration: TestDeclaration, execution: TestExecution) -> dict[str, object] | None:
    report_name = _PARAM_SUFFIX_RE.sub("", execution.name) if execution.name.endswith("]") else execution.name
    if report_name != declaration.name:
        return None
    classname = execution.classname
    if declaration.suite:
        suffix = ".".join(declaration.suite)
        if classname is not None and classname != suffix and not classname.endswith("." + suffix):
            return None
    if execution.file_path is not None:
        if normalize_rel_path(execution.file_path) != declaration.file:
            return None
        method = "python:file+name" + ("+class" if declaration.suite else "")
        return _detail(method, execution)
    # No file attribute: derive the pytest module path from classname.
    if classname is None:
        return None
    module_classname = classname
    if declaration.suite:
        suffix = "." + ".".join(declaration.suite)
        if not module_classname.endswith(suffix):
            return None
        module_classname = module_classname[: -len(suffix)]
    module_path = module_classname.replace(".", "/")
    candidates = {f"{module_path}.py", f"{module_path}.pyi", f"{module_path}/__init__.py"}
    if declaration.file not in candidates:
        return None
    return _detail("python:name+classname-derived-file", execution)


def _match_java(declaration: TestDeclaration, execution: TestExecution) -> dict[str, object] | None:
    if execution.name != declaration.name:
        return None
    if execution.classname is not None:
        classname = execution.classname.replace("$", ".")
        if classname != declaration.class_name:
            return None
        if execution.file_path is not None and normalize_rel_path(execution.file_path) != declaration.file:
            return None
        return _detail("junit:classname+name", execution)
    if execution.file_path is not None and normalize_rel_path(execution.file_path) == declaration.file:
        return _detail("junit:file+name", execution)
    return None


def _match_javascript(declaration: TestDeclaration, execution: TestExecution) -> dict[str, object] | None:
    title_matches = execution.name == declaration.name
    full_matches = (
        execution.full_name is not None
        and declaration.full_name is not None
        and execution.full_name == declaration.full_name
    )
    if not (title_matches or full_matches):
        return None
    if execution.file_path is not None:
        if normalize_rel_path(execution.file_path) != declaration.file:
            return None
        if execution.report_format == "json" and execution.suite != declaration.suite:
            return None
        if declaration.suite and execution.report_format == "junit":
            joined_space = " ".join(declaration.suite)
            joined_arrow = " > ".join(declaration.suite)
            if execution.classname not in (joined_space, joined_arrow, None) and not title_matches:
                return None
        method = "jest-like:file+title+ancestorTitles" if execution.report_format == "json" else "junit:file+title"
        return _detail(method, execution)
    if execution.report_format == "json":
        return None
    # JUnit XML for JS runners often omits the file attribute: require class/suite identity.
    if not declaration.suite:
        return None
    joined_space = " ".join(declaration.suite)
    joined_arrow = " > ".join(declaration.suite)
    if execution.classname not in (joined_space, joined_arrow) and execution.full_name != declaration.full_name:
        return None
    return _detail("junit:suite+title", execution)


def _match_rust(declaration: TestDeclaration, execution: TestExecution) -> dict[str, object] | None:
    segments = execution.name.split("::")
    if segments[-1] != declaration.name:
        return None
    module_path = "::".join(declaration.suite)
    if len(segments) > 1:
        prefix = "::".join(segments[:-1])
        if not module_path or not (prefix == module_path or prefix.endswith("::" + module_path)):
            return None
    if execution.file_path is not None:
        if normalize_rel_path(execution.file_path) != declaration.file:
            return None
        return _detail("junit:file+name", execution)
    if execution.classname is not None:
        classname = execution.classname
        if module_path:
            normalized_classname = classname.replace(".", "::")
            if not (
                normalized_classname == module_path
                or normalized_classname.endswith("::" + module_path)
            ):
                return None
        return _detail("junit:classname-module+name", execution)
    return None


def _partial_python(declaration: TestDeclaration, execution: TestExecution) -> bool:
    report_name = _PARAM_SUFFIX_RE.sub("", execution.name) if execution.name.endswith("]") else execution.name
    if report_name != declaration.name:
        return False
    if execution.file_path is not None or execution.classname is not None:
        return False
    return True


def _partial_java(declaration: TestDeclaration, execution: TestExecution) -> bool:
    if execution.name != declaration.name:
        return False
    return execution.classname is None and execution.file_path is None


def _partial_javascript(declaration: TestDeclaration, execution: TestExecution) -> bool:
    title_matches = execution.name == declaration.name
    full_matches = (
        execution.full_name is not None
        and declaration.full_name is not None
        and execution.full_name == declaration.full_name
    )
    if not (title_matches or full_matches):
        return False
    if execution.file_path is not None:
        return False
    if execution.suite and execution.suite != declaration.suite:
        return False
    if declaration.suite and execution.report_format == "junit":
        if execution.classname is not None and execution.classname not in (
            " ".join(declaration.suite),
            " > ".join(declaration.suite),
        ):
            return False
    return True


def _partial_rust(declaration: TestDeclaration, execution: TestExecution) -> bool:
    segments = execution.name.split("::")
    if segments[-1] != declaration.name:
        return False
    if execution.file_path is not None or execution.classname is not None:
        return False
    module_path = "::".join(declaration.suite)
    if len(segments) > 1:
        prefix = "::".join(segments[:-1])
        if not module_path or not (prefix == module_path or prefix.endswith("::" + module_path)):
            return False
    return True


def correlate(declaration: TestDeclaration, executions: Sequence[TestExecution]) -> CorrelationOutcome:
    """Find executions matching ``declaration``; never guess on ambiguity.

    Executions whose test name matches but which lack the file/class identity
    needed to confirm or reject the source declaration are reported as
    ambiguous candidates (``AMBIGUOUS_TEST`` upstream), not silently dropped.
    """
    if declaration.language == "python":
        matcher = _match_python
        partial = _partial_python
    elif declaration.language == "java":
        matcher = _match_java
        partial = _partial_java
    elif declaration.language in ("javascript", "typescript"):
        matcher = _match_javascript
        partial = _partial_javascript
    elif declaration.language == "rust":
        matcher = _match_rust
        partial = _partial_rust
    else:
        return CorrelationOutcome(reason="not_found")

    matches: list[TestExecution] = []
    details: list[dict[str, object]] = []
    unresolved: list[TestExecution] = []
    unresolved_details: list[dict[str, object]] = []
    for execution in executions:
        detail = matcher(declaration, execution)
        if detail is not None:
            matches.append(execution)
            details.append(detail)
        elif partial(declaration, execution):
            unresolved.append(execution)
            unresolved_details.append(_detail("ambiguous:insufficient-execution-identity", execution))
    if len(matches) == 1 and not unresolved:
        return CorrelationOutcome(matches=matches, match_details=details)
    if matches or unresolved:
        return CorrelationOutcome(
            matches=[*matches, *unresolved],
            match_details=[*details, *unresolved_details],
            reason="ambiguous",
        )
    return CorrelationOutcome(reason="not_found")
