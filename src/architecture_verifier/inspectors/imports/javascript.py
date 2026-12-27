"""JavaScript / TypeScript import adapter based on a small language-aware lexer.

Supported forms:
* ES static imports: ``import 'x'``, ``import a from 'x'``,
  ``import * as ns from 'x'``, ``import { a as b } from 'x'``,
  ``import type { T } from 'x'`` (TypeScript)
* Re-exports: ``export { a } from 'x'``, ``export * from 'x'``
* CommonJS ``require('x')`` (including TS ``import x = require('x')``)
* Dynamic ``import('x')`` when the argument is a plain string literal

The lexer strips line/block comments, handles single/double quoted strings,
template literals with nested ``${...}`` expressions, and regex literals so
import-like text inside them is never reported. Limitations: code inside
template-literal interpolations is skipped (not tokenized), dynamic imports
with computed expressions are ignored, and full ECMAScript/TypeScript grammar
is not parsed.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass

from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportReference

_TS_EXTENSIONS = frozenset({".ts", ".tsx", ".mts", ".cts"})
_ALL_EXTENSIONS = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})

_KEYWORDS_BEFORE_REGEX = frozenset(
    {
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "new",
        "delete",
        "void",
        "throw",
        "do",
        "else",
        "yield",
        "await",
        "instanceof",
    }
)

_EXPORT_DECL_KEYWORDS = frozenset(
    {"const", "let", "var", "function", "class", "import", "export", "async", "interface", "enum", "namespace", "declare"}
)


@dataclass(frozen=True)
class _Tok:
    kind: str  # "id" | "string" | "template" | "regex" | "number" | "punct"
    value: str
    line: int
    start: int
    end: int


def _is_ident_start(char: str) -> bool:
    return char.isalpha() or char in "_$"


def _is_ident_part(char: str) -> bool:
    return char.isalnum() or char in "_$"


class _Lexer:
    def __init__(self, source: str) -> None:
        self.source = source
        self.length = len(source)
        self.tokens: list[_Tok] = []
        self.line = 1
        # (text without delimiters, start_line, end_line, whole_line)
        self.comments: list[tuple[str, int, int, bool]] = []

    def _whole_line(self, index: int) -> bool:
        line_start = self.source.rfind("\n", 0, index) + 1
        return self.source[line_start:index].strip() == ""

    def tokenize(self) -> list[_Tok]:
        i = 0
        if self.source.startswith("#!"):
            i = self._skip_line_comment(0, record=False)
        while i < self.length:
            char = self.source[i]
            if char == "\n":
                self.line += 1
                i += 1
                continue
            if char.isspace():
                i += 1
                continue
            if char == "/" and i + 1 < self.length and self.source[i + 1] == "/":
                i = self._skip_line_comment(i)
                continue
            if char == "/" and i + 1 < self.length and self.source[i + 1] == "*":
                i = self._skip_block_comment(i)
                continue
            if char in ("'", '"'):
                i = self._read_string(i, char)
                continue
            if char == "`":
                i = self._read_template(i)
                continue
            if char == "/" and self._regex_allowed():
                regex_end = self._try_read_regex(i)
                if regex_end is not None:
                    self.tokens.append(_Tok("regex", self.source[i:regex_end], self.line, i, regex_end))
                    i = regex_end
                    continue
            if _is_ident_start(char):
                j = i + 1
                while j < self.length and _is_ident_part(self.source[j]):
                    j += 1
                self.tokens.append(_Tok("id", self.source[i:j], self.line, i, j))
                i = j
                continue
            if char.isdigit():
                j = i + 1
                while j < self.length and (self.source[j].isalnum() or self.source[j] in "_."):
                    j += 1
                self.tokens.append(_Tok("number", self.source[i:j], self.line, i, j))
                i = j
                continue
            self.tokens.append(_Tok("punct", char, self.line, i, i + 1))
            i += 1
        return self.tokens

    def _skip_line_comment(self, start: int, *, record: bool = True) -> int:
        j = self.source.find("\n", start)
        end = self.length if j == -1 else j
        if record:
            self.comments.append((self.source[start + 2 : end], self.line, self.line, self._whole_line(start)))
        return end

    def _skip_block_comment(self, start: int) -> int:
        start_line = self.line
        end = self.source.find("*/", start + 2)
        if end == -1:
            raise ImportParseError("Unterminated block comment", line=start_line)
        end_line = start_line + self.source.count("\n", start, end + 2)
        self.comments.append((self.source[start + 2 : end], start_line, end_line, self._whole_line(start)))
        self.line = end_line
        return end + 2

    def _regex_allowed(self) -> bool:
        if not self.tokens:
            return True
        prev = self.tokens[-1]
        if prev.kind in ("number", "string", "template", "regex"):
            return False
        if prev.kind == "id":
            return prev.value in _KEYWORDS_BEFORE_REGEX
        if prev.kind == "punct":
            return prev.value not in (")", "]", "}")
        return True

    def _try_read_regex(self, start: int) -> int | None:
        j = start + 1
        in_class = False
        while j < self.length:
            char = self.source[j]
            if char == "\\" and j + 1 < self.length:
                j += 2
                continue
            if char == "\n":
                return None
            if char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif char == "/" and not in_class:
                j += 1
                while j < self.length and self.source[j].isalpha():
                    j += 1
                return j
            j += 1
        return None

    def _read_string(self, start: int, quote: str) -> int:
        start_line = self.line
        chars: list[str] = []
        j = start + 1
        while j < self.length:
            char = self.source[j]
            if char == "\\":
                if j + 1 >= self.length:
                    break
                nxt = self.source[j + 1]
                if nxt == "\n":
                    self.line += 1
                    j += 2
                    continue
                mapping = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
                chars.append(mapping.get(nxt, nxt))
                j += 2
                continue
            if char == quote:
                self.tokens.append(_Tok("string", "".join(chars), start_line, start, j + 1))
                return j + 1
            if char == "\n":
                break
            chars.append(char)
            j += 1
        raise ImportParseError("Unterminated string literal", line=start_line)

    def _read_template(self, start: int) -> int:
        start_line = self.line
        end_index, end_line = _skip_template(self.source, start, self.line)
        self.line = end_line
        self.tokens.append(_Tok("template", self.source[start:end_index], start_line, start, end_index))
        return end_index


def _skip_template_expr(source: str, start: int, line: int) -> tuple[int, int]:
    """Skip ``${ ... }`` content; returns index after closing ``}`` and line."""
    j = start
    depth = 1
    n = len(source)
    while j < n:
        char = source[j]
        if char == "\n":
            line += 1
            j += 1
            continue
        if char == "'" or char == '"':
            j, line = _skip_quoted(source, j, char, line)
            continue
        if char == "`":
            j, line = _skip_template(source, j, line)
            continue
        if char == "/" and j + 1 < n and source[j + 1] == "/":
            end = source.find("\n", j)
            j = n if end == -1 else end
            continue
        if char == "/" and j + 1 < n and source[j + 1] == "*":
            end = source.find("*/", j + 2)
            if end == -1:
                raise ImportParseError("Unterminated block comment", line=line)
            line += source.count("\n", j, end + 2)
            j = end + 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return j + 1, line
        j += 1
    raise ImportParseError("Unterminated template literal expression", line=line)


def _skip_quoted(source: str, start: int, quote: str, line: int) -> tuple[int, int]:
    j = start + 1
    n = len(source)
    while j < n:
        char = source[j]
        if char == "\\":
            if j + 1 < n and source[j + 1] == "\n":
                line += 1
            j += 2
            continue
        if char == quote:
            return j + 1, line
        if char == "\n":
            raise ImportParseError("Unterminated string literal inside template expression", line=line)
        j += 1
    raise ImportParseError("Unterminated string literal inside template expression", line=line)


def _skip_template(source: str, start: int, line: int) -> tuple[int, int]:
    j = start + 1
    n = len(source)
    while j < n:
        char = source[j]
        if char == "\\":
            if j + 1 < n and source[j + 1] == "\n":
                line += 1
            j += 2
            continue
        if char == "\n":
            line += 1
            j += 1
            continue
        if char == "`":
            return j + 1, line
        if char == "$" and j + 1 < n and source[j + 1] == "{":
            j, line = _skip_template_expr(source, j + 2, line)
            continue
        j += 1
    raise ImportParseError("Unterminated template literal", line=line)


def _collapse_slice(source: str, first: _Tok, last: _Tok) -> str:
    return " ".join(source[first.start : last.end].split())


def _is_relative_specifier(spec: str) -> bool:
    return spec in (".", "..") or spec.startswith("./") or spec.startswith("../")


def _resolve_js_relative(path: str, spec: str) -> str | None:
    base_dir = posixpath.dirname(normalize_rel_path(path))
    joined = posixpath.normpath(posixpath.join(base_dir, spec))
    if joined in (".", "..") or joined.startswith("../") or joined.startswith("/"):
        return None
    return joined


class JavaScriptImportAdapter:
    """Extract imports and re-exports from JavaScript and TypeScript files."""

    name = "javascript-typescript"
    extensions = _ALL_EXTENSIONS

    def extract(self, source: str, path: str) -> list[ImportReference]:
        rel_path = normalize_rel_path(path)
        language = "typescript" if posixpath.splitext(rel_path)[1] in _TS_EXTENSIONS else "javascript"
        tokens = _Lexer(source).tokenize()
        count = len(tokens)
        refs: list[ImportReference] = []

        def add(spec_token: _Tok, kind: str, line: int, first: _Tok, last: _Tok) -> None:
            spec = spec_token.value
            relative = _is_relative_specifier(spec)
            refs.append(
                ImportReference(
                    language=language,
                    file=rel_path,
                    line=line,
                    raw=_collapse_slice(source, first, last),
                    target=spec,
                    kind=kind,
                    relative=relative,
                    relative_base=_resolve_js_relative(rel_path, spec) if relative else None,
                )
            )

        index = 0
        while index < count:
            tok = tokens[index]
            prev = tokens[index - 1] if index > 0 else None
            nxt = tokens[index + 1] if index + 1 < count else None
            after_prev_dot = prev is not None and prev.kind == "punct" and prev.value == "."

            if tok.kind == "id" and tok.value == "import" and not after_prev_dot:
                if nxt is not None and nxt.kind == "punct" and nxt.value == "(":
                    if (
                        index + 3 < count
                        and tokens[index + 2].kind == "string"
                        and tokens[index + 3].kind == "punct"
                        and tokens[index + 3].value == ")"
                    ):
                        add(tokens[index + 2], "dynamic-import", tok.line, tok, tokens[index + 3])
                        index += 4
                        continue
                    index += 1
                    continue
                if nxt is not None and nxt.kind == "string":
                    add(nxt, "import", tok.line, tok, nxt)
                    index += 2
                    continue
                if nxt is not None and nxt.kind == "punct" and nxt.value in (".", ":", ",", "}", ")", "]"):
                    index += 1
                    continue
                found = False
                j = index + 1
                depth = 0
                last_line = tok.line
                steps = 0
                while j < count and steps < 300:
                    tj = tokens[j]
                    if tj.kind == "punct" and tj.value in (";", "="):
                        break
                    if tj.kind == "punct" and tj.value == "{":
                        depth += 1
                    elif tj.kind == "punct" and tj.value == "}":
                        depth = max(0, depth - 1)
                    if depth == 0 and tj.line > last_line and not (tj.kind == "punct" and tj.value == "}"):
                        from_clause = (
                            tj.kind == "id"
                            and tj.value == "from"
                            and j + 1 < count
                            and tokens[j + 1].kind == "string"
                        )
                        if not from_clause:
                            break
                    if (
                        tj.kind == "id"
                        and tj.value == "from"
                        and depth == 0
                        and j + 1 < count
                        and tokens[j + 1].kind == "string"
                    ):
                        add(tokens[j + 1], "import", tok.line, tok, tokens[j + 1])
                        index = j + 2
                        found = True
                        break
                    if tj.kind == "punct" and tj.value == "(" and depth == 0:
                        break
                    last_line = tj.line
                    j += 1
                    steps += 1
                if found:
                    continue
                index += 1
                continue

            if tok.kind == "id" and tok.value == "export" and not after_prev_dot:
                found = False
                j = index + 1
                depth = 0
                last_line = tok.line
                steps = 0
                while j < count and steps < 200:
                    tj = tokens[j]
                    if tj.kind == "punct" and tj.value == ";":
                        break
                    if tj.kind == "punct" and tj.value == "{":
                        depth += 1
                    elif tj.kind == "punct" and tj.value == "}":
                        depth = max(0, depth - 1)
                    if depth == 0 and tj.line > last_line and not (tj.kind == "punct" and tj.value == "}"):
                        from_clause = (
                            tj.kind == "id"
                            and tj.value == "from"
                            and j + 1 < count
                            and tokens[j + 1].kind == "string"
                        )
                        if not from_clause:
                            break
                    if (
                        tj.kind == "id"
                        and tj.value == "from"
                        and depth == 0
                        and j + 1 < count
                        and tokens[j + 1].kind == "string"
                    ):
                        add(tokens[j + 1], "export-from", tok.line, tok, tokens[j + 1])
                        index = j + 2
                        found = True
                        break
                    if depth == 0 and tj.kind == "punct" and tj.value in ("=", "("):
                        break
                    if depth == 0 and tj.kind == "id" and tj.value in _EXPORT_DECL_KEYWORDS:
                        break
                    last_line = tj.line
                    j += 1
                    steps += 1
                if found:
                    continue
                index += 1
                continue

            if tok.kind == "id" and tok.value == "require" and not after_prev_dot:
                if (
                    index + 3 < count
                    and tokens[index + 1].kind == "punct"
                    and tokens[index + 1].value == "("
                    and tokens[index + 2].kind == "string"
                    and tokens[index + 3].kind == "punct"
                    and tokens[index + 3].value == ")"
                ):
                    add(tokens[index + 2], "require", tok.line, tok, tokens[index + 3])
                    index += 4
                    continue

            index += 1

        refs.sort(key=lambda ref: (ref.line, ref.target))
        return refs
