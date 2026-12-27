"""JavaScript/TypeScript annotation adapter.

Reuses the language-aware JS/TS lexer from the import adapter (strings, template
literals and regex literals are tokenized so annotation markers inside them are
never seen; ``//`` and ``/* ... */`` comments are recorded).

Recognized tests: ``test("name", ...)`` and ``it("name", ...)`` calls, including
``.only``/``.skip``/``.todo``/``.concurrent`` modifiers, inside zero or more
nested ``describe("suite", () => { ... })`` blocks. Tests declared through
helper functions, loops or dynamic computed titles are not recognized.
"""

from __future__ import annotations

import posixpath

from architecture_verifier.annotations.base import (
    AnnotationFileScan,
    AnnotationParseError,
    Comment,
    TestDeclaration,
)
from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.javascript import _Lexer, _Tok

_TS_EXTENSIONS = frozenset({".ts", ".tsx", ".mts", ".cts"})


def _literal_value(token: _Tok) -> str | None:
    if token.kind == "string":
        return token.value
    if token.kind == "template":
        raw = token.value
        if raw.startswith("`") and raw.endswith("`") and "${" not in raw:
            return raw[1:-1]
    return None


def _call_paren_index(tokens: list[_Tok], index: int) -> int | None:
    """Return index of ``(`` for ``keyword(...)`` or ``keyword.modifier(...)``."""
    j = index + 1
    while j + 1 < len(tokens) and tokens[j].kind == "punct" and tokens[j].value == ".":
        if tokens[j + 1].kind != "id":
            return None
        j += 2
    if j < len(tokens) and tokens[j].kind == "punct" and tokens[j].value == "(":
        return j
    return None


class JavaScriptAnnotationAdapter:
    name = "javascript-typescript"
    extensions = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})

    def extract(self, source: str, path: str) -> AnnotationFileScan:
        rel_path = normalize_rel_path(path)
        lexer = _Lexer(source)
        try:
            tokens = lexer.tokenize()
        except ImportParseError as exc:
            raise AnnotationParseError(exc.message, line=exc.line) from exc
        comments = tuple(
            Comment(text=text, start_line=start, end_line=end, whole_line=whole_line)
            for text, start, end, whole_line in lexer.comments
        )
        language = "typescript" if posixpath.splitext(rel_path)[1].lower() in _TS_EXTENSIONS else "javascript"

        tests: list[TestDeclaration] = []
        brace_depth = 0
        pending_describe: str | None = None
        active_describes: list[tuple[int, str]] = []
        count = len(tokens)

        for index, token in enumerate(tokens):
            prev = tokens[index - 1] if index > 0 else None
            prev_is_dot = prev is not None and prev.kind == "punct" and prev.value == "."

            if token.kind == "punct" and token.value == "}":
                if active_describes and active_describes[-1][0] == brace_depth:
                    active_describes.pop()
                brace_depth = max(0, brace_depth - 1)
                continue
            if token.kind == "punct" and token.value == "{":
                brace_depth += 1
                if pending_describe is not None:
                    active_describes.append((brace_depth, pending_describe))
                    pending_describe = None
                continue

            if token.kind != "id" or prev_is_dot:
                continue

            if token.value == "describe":
                paren = _call_paren_index(tokens, index)
                if paren is None or paren + 1 >= count:
                    continue
                title = _literal_value(tokens[paren + 1])
                if title is not None:
                    pending_describe = title
                continue

            if token.value in ("test", "it"):
                paren = _call_paren_index(tokens, index)
                if paren is None or paren + 2 >= count:
                    continue
                title = _literal_value(tokens[paren + 1])
                if title is None:
                    continue
                following = tokens[paren + 2]
                if not (following.kind == "punct" and following.value in (",", ")")):
                    continue
                suite = tuple(name for _, name in active_describes)
                display_parts = [*suite, title]
                full_name = " ".join(display_parts)
                identity = f"{rel_path}::{' > '.join(display_parts)}"
                tests.append(
                    TestDeclaration(
                        file=rel_path,
                        line=token.line,
                        header_line=token.line,
                        name=title,
                        identity=identity,
                        language=language,
                        framework="jest-vitest",
                        suite=suite,
                        full_name=full_name,
                    )
                )

        return AnnotationFileScan(comments=comments, tests=tuple(tests))
