"""Java annotation adapter using a comment/string-aware lexer.

Recognized tests: methods annotated with JUnit ``@Test`` (simple or
fully-qualified, e.g. ``@org.junit.jupiter.api.Test``). Package and enclosing
class names are tracked to build the test identity used for correlating JUnit
XML reports (``classname`` + ``name``).

Limitations: lexical scanner, not a full Java parser. Nested/anonymous classes
are handled heuristically, annotations on constructor-less records or generated
test sources are not recognized, and unicode escapes in identifiers are not
decoded. Missing brace tracking in malformed source can hide later methods.
"""

from __future__ import annotations

from dataclasses import dataclass

from architecture_verifier.annotations.base import (
    AnnotationFileScan,
    AnnotationParseError,
    Comment,
    TestDeclaration,
)
from architecture_verifier.identification.globs import normalize_rel_path

_KEYWORDS = frozenset(
    {
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "return",
        "new",
        "throw",
        "class",
        "interface",
        "enum",
        "record",
        "package",
        "import",
        "synchronized",
        "try",
        "do",
        "else",
        "assert",
        "super",
        "this",
        "case",
        "default",
        "break",
        "continue",
        "instanceof",
        "yield",
        "sealed",
        "permits",
        "extends",
        "implements",
        "throws",
    }
)


@dataclass(frozen=True)
class _Tok:
    kind: str  # "id" | "string" | "char" | "number" | "punct"
    value: str
    line: int


def _lex(source: str) -> tuple[list[_Tok], list[Comment]]:
    tokens: list[_Tok] = []
    comments: list[Comment] = []
    i = 0
    n = len(source)
    line = 1

    def whole_line_at(index: int) -> bool:
        line_start = source.rfind("\n", 0, index) + 1
        return source[line_start:index].strip() == ""

    while i < n:
        char = source[i]
        if char == "\n":
            line += 1
            i += 1
            continue
        if char.isspace():
            i += 1
            continue
        if char == "/" and i + 1 < n and source[i + 1] == "/":
            end = source.find("\n", i)
            end = n if end == -1 else end
            comments.append(Comment(source[i + 2 : end], line, line, whole_line_at(i)))
            i = end
            continue
        if char == "/" and i + 1 < n and source[i + 1] == "*":
            start_line = line
            end = source.find("*/", i + 2)
            if end == -1:
                raise AnnotationParseError("Unterminated block comment", line=start_line)
            end_line = start_line + source.count("\n", i, end + 2)
            comments.append(Comment(source[i + 2 : end], start_line, end_line, whole_line_at(i)))
            line = end_line
            i = end + 2
            continue
        if source.startswith('"""', i):
            start_line = line
            j = i + 3
            closed = False
            while j < n:
                if source[j] == "\\":
                    j += 2
                    continue
                if source.startswith('"""', j):
                    j += 3
                    closed = True
                    break
                if source[j] == "\n":
                    line += 1
                j += 1
            if not closed:
                raise AnnotationParseError("Unterminated text block", line=start_line)
            tokens.append(_Tok("string", "", start_line))
            i = j
            continue
        if char == '"' or char == "'":
            quote = char
            start_line = line
            j = i + 1
            closed = False
            while j < n:
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == quote:
                    j += 1
                    closed = True
                    break
                if source[j] == "\n":
                    break
                j += 1
            if not closed:
                raise AnnotationParseError("Unterminated string or character literal", line=start_line)
            tokens.append(_Tok("string" if quote == '"' else "char", "", start_line))
            i = j
            continue
        if char.isalpha() or char in "_$":
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in "_$"):
                j += 1
            tokens.append(_Tok("id", source[i:j], line))
            i = j
            continue
        if char.isdigit():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in "._"):
                j += 1
            tokens.append(_Tok("number", source[i:j], line))
            i = j
            continue
        tokens.append(_Tok("punct", char, line))
        i += 1
    return tokens, comments


def _is_punct(tokens: list[_Tok], index: int, value: str) -> bool:
    return 0 <= index < len(tokens) and tokens[index].kind == "punct" and tokens[index].value == value


def _parse_package(tokens: list[_Tok]) -> str:
    for index, token in enumerate(tokens):
        if token.kind == "id" and token.value == "package":
            parts: list[str] = []
            j = index + 1
            while j < len(tokens) and not _is_punct(tokens, j, ";"):
                if tokens[j].kind == "id" or _is_punct(tokens, j, "."):
                    parts.append(tokens[j].value)
                j += 1
            return "".join(parts)
    return ""


def _annotation_names(header: list[_Tok]) -> list[str]:
    names: list[str] = []
    index = 0
    while index < len(header):
        if not _is_punct(header, index, "@"):
            index += 1
            continue
        j = index + 1
        parts: list[str] = []
        while j < len(header):
            tok = header[j]
            if tok.kind == "id":
                parts.append(tok.value)
                j += 1
                if _is_punct(header, j, "."):
                    j += 1
                    continue
                break
            break
        if parts:
            names.append(".".join(parts))
        index = max(j, index + 1)
    return names


class JavaAnnotationAdapter:
    name = "java"
    extensions = frozenset({".java"})

    def extract(self, source: str, path: str) -> AnnotationFileScan:
        rel_path = normalize_rel_path(path)
        tokens, comments = _lex(source)
        package = _parse_package(tokens)
        tests: list[TestDeclaration] = []

        brace_depth = 0
        class_stack: list[tuple[str, int]] = []
        pending_class: str | None = None
        count = len(tokens)
        index = 0

        while index < count:
            token = tokens[index]
            prev = tokens[index - 1] if index > 0 else None
            prev_is_dot = prev is not None and prev.kind == "punct" and prev.value == "."

            if token.kind == "punct" and token.value == "}":
                if class_stack and class_stack[-1][1] == brace_depth:
                    class_stack.pop()
                brace_depth = max(0, brace_depth - 1)
                index += 1
                continue
            if token.kind == "punct" and token.value == "{":
                brace_depth += 1
                if pending_class is not None:
                    class_stack.append((pending_class, brace_depth))
                    pending_class = None
                index += 1
                continue

            if token.kind == "id" and token.value in ("class", "interface", "enum", "record") and not prev_is_dot:
                if index + 1 < count and tokens[index + 1].kind == "id":
                    pending_class = tokens[index + 1].value
                index += 1
                continue

            if (
                token.kind == "id"
                and token.value not in _KEYWORDS
                and class_stack
                and brace_depth == class_stack[-1][1]
                and index + 1 < count
                and _is_punct(tokens, index + 1, "(")
                and prev is not None
                and (prev.kind == "id" or (prev.kind == "punct" and prev.value in (">", "]")))
            ):
                boundary = index - 1
                while boundary >= 0:
                    boundary_token = tokens[boundary]
                    if boundary_token.kind == "punct" and boundary_token.value in (";", "{", "}"):
                        break
                    boundary -= 1
                header = tokens[boundary + 1 : index]
                annotations = _annotation_names(header)
                if any(name.split(".")[-1] == "Test" for name in annotations):
                    class_names = [name for name, _ in class_stack]
                    simple_class = ".".join(class_names)
                    class_name = f"{package}.{simple_class}" if package else simple_class
                    name = token.value
                    tests.append(
                        TestDeclaration(
                            file=rel_path,
                            line=token.line,
                            header_line=header[0].line if header else token.line,
                            name=name,
                            identity=f"{class_name}#{name}",
                            language="java",
                            framework="junit",
                            suite=tuple(class_names),
                            class_name=class_name,
                            full_name=f"{class_name}.{name}",
                        )
                    )
            index += 1

        return AnnotationFileScan(comments=tuple(comments), tests=tuple(tests))
