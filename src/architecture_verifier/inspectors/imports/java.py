"""Java import adapter based on a comment/string-aware lexer.

Supported:
* ``import a.b.C;`` (target ``a.b.C``)
* ``import a.b.*;`` (target ``a.b``)
* ``import static a.b.C.member;`` (target ``a.b.C.member``)

``package`` declarations are ignored (they are not dependencies). Limitations:
the adapter is a lexical scanner, not a full Java parser: same-package and
fully-qualified references without an ``import`` statement are not detected,
and malformed non-import syntax is not diagnosed (unterminated comments,
strings, and text blocks raise ``ImportParseError``).
"""

from __future__ import annotations

from dataclasses import dataclass

from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportReference


@dataclass(frozen=True)
class _Tok:
    kind: str  # "id" | "string" | "char" | "punct"
    value: str
    line: int
    start: int
    end: int


def _tokenize(source: str, path: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    i = 0
    n = len(source)
    line = 1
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
            i = n if end == -1 else end
            continue
        if char == "/" and i + 1 < n and source[i + 1] == "*":
            start_line = line
            end = source.find("*/", i + 2)
            if end == -1:
                raise ImportParseError("Unterminated block comment", line=start_line)
            line += source.count("\n", i, end + 2)
            i = end + 2
            continue
        if source.startswith('"""', i):
            start_line = line
            start = i
            j = i + 3
            closed = False
            while j < n:
                if source[j] == "\\":
                    if j + 1 < n and source[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if source[j] == "\n":
                    line += 1
                    j += 1
                    continue
                if source.startswith('"""', j):
                    j += 3
                    closed = True
                    break
                j += 1
            if not closed:
                raise ImportParseError("Unterminated text block", line=start_line)
            tokens.append(_Tok("string", "", start_line, start, j))
            i = j
            continue
        if char == '"' or char == "'":
            quote = char
            start_line = line
            start = i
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
                raise ImportParseError("Unterminated string or character literal", line=start_line)
            tokens.append(_Tok("string" if quote == '"' else "char", "", start_line, start, j))
            i = j
            continue
        if char.isalpha() or char in "_$":
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in "_$"):
                j += 1
            tokens.append(_Tok("id", source[i:j], line, i, j))
            i = j
            continue
        if char.isdigit():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in "._"):
                j += 1
            tokens.append(_Tok("number", source[i:j], line, i, j))
            i = j
            continue
        tokens.append(_Tok("punct", char, line, i, i + 1))
        i += 1
    return tokens


def _collapse(text: str) -> str:
    return " ".join(text.split())


class JavaImportAdapter:
    """Extract ``import`` declarations from Java source files."""

    name = "java"
    extensions = frozenset({".java"})

    def extract(self, source: str, path: str) -> list[ImportReference]:
        rel_path = normalize_rel_path(path)
        tokens = _tokenize(source, rel_path)
        refs: list[ImportReference] = []
        count = len(tokens)
        index = 0
        while index < count:
            tok = tokens[index]
            if tok.kind == "id" and tok.value == "import":
                j = index + 1
                if j < count and tokens[j].kind == "id" and tokens[j].value == "static":
                    j += 1
                parts: list[str] = []
                last = tok
                terminated = False
                while j < count:
                    tj = tokens[j]
                    if tj.kind == "punct" and tj.value == ";":
                        last = tj
                        j += 1
                        terminated = True
                        break
                    if tj.kind == "id" or (tj.kind == "punct" and tj.value in (".", "*")):
                        parts.append(tj.value)
                        last = tj
                        j += 1
                        continue
                    break
                if not terminated:
                    index += 1
                    continue
                name = "".join(parts)
                if name.endswith(".*"):
                    target = name[:-2]
                else:
                    target = name
                if target:
                    refs.append(
                        ImportReference(
                            language="java",
                            file=rel_path,
                            line=tok.line,
                            raw=_collapse(source[tok.start : last.end]),
                            target=target,
                            kind="import",
                        )
                    )
                index = j
                continue
            index += 1
        refs.sort(key=lambda ref: (ref.line, ref.target))
        return refs
