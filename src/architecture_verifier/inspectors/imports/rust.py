"""Rust import adapter based on a comment/string-aware lexer and ``use`` tree parser.

Supported:
* ``use crate::x::{y, z};``, nested groups, ``self``, ``*`` and ``as`` aliases
  (one reference per expanded leaf path, e.g. ``crate::x::y``)
* ``use super::...`` / ``use self::...`` (also given a best-effort
  target-relative ``relative_base`` derived from the Rust module file layout)
* ``mod x;`` external module declarations (inline ``mod x { ... }`` ignored)
* ``extern crate foo;``

Limitations: this is not a full Rust parser. ``crate::`` targets are matched
only through model ``import_prefixes`` (the adapter does not know Cargo crate
roots), ``use`` renames are dropped, macro-generated imports are invisible,
and malformed non-import syntax is not diagnosed. Unterminated comments or
literals raise ``ImportParseError``.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass

from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportReference

_RAW_STRING_RE = re.compile(r'(?:br|cr|r)(#*)"')


@dataclass(frozen=True)
class _Tok:
    kind: str  # "id" | "string" | "char" | "lifetime" | "number" | "punct"
    value: str
    line: int
    start: int
    end: int


def _is_ident_start(char: str) -> bool:
    return char.isalpha() or char == "_"


def _is_ident_part(char: str) -> bool:
    return char.isalnum() or char == "_"


def _tokenize(source: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    i = 0
    n = len(source)
    line = 1

    def read_string(token_start: int, quote_index: int, start_line: int) -> int:
        nonlocal line
        j = quote_index + 1
        while j < n:
            char = source[j]
            if char == "\\":
                if j + 1 < n and source[j + 1] == "\n":
                    line += 1
                j += 2
                continue
            if char == '"':
                tokens.append(_Tok("string", "", start_line, token_start, j + 1))
                return j + 1
            if char == "\n":
                line += 1
            j += 1
        raise ImportParseError("Unterminated string literal", line=start_line)

    def read_char_literal(quote_index: int, token_start: int, start_line: int) -> int | None:
        if quote_index + 1 >= n:
            return None
        nxt = source[quote_index + 1]
        if nxt == "\\":
            k = quote_index + 3
            limit = min(n, quote_index + 20)
            while k < limit and source[k] not in ("'", "\n"):
                k += 1
            if k < n and source[k] == "'":
                tokens.append(_Tok("char", "", start_line, token_start, k + 1))
                return k + 1
            return None
        if nxt in ("\n", "'"):
            return None
        if quote_index + 2 < n and source[quote_index + 2] == "'":
            tokens.append(_Tok("char", "", start_line, token_start, quote_index + 3))
            return quote_index + 3
        return None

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
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if source.startswith("/*", j):
                    depth += 1
                    j += 2
                elif source.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    if source[j] == "\n":
                        line += 1
                    j += 1
            if depth > 0:
                raise ImportParseError("Unterminated block comment", line=start_line)
            i = j
            continue

        prefix_boundary = i == 0 or not _is_ident_part(source[i - 1])
        if char in "bcr" and prefix_boundary:
            raw_match = _RAW_STRING_RE.match(source, i)
            if raw_match is not None:
                start_line = line
                hashes = raw_match.group(1)
                delimiter = '"' + hashes
                content_start = raw_match.end()
                end = source.find(delimiter, content_start)
                if end == -1:
                    raise ImportParseError("Unterminated raw string literal", line=start_line)
                token_end = end + len(delimiter)
                line += source.count("\n", i, token_end)
                tokens.append(_Tok("string", "", start_line, i, token_end))
                i = token_end
                continue
            if char in "bc" and i + 1 < n and source[i + 1] == '"':
                i = read_string(i, i + 1, line)
                continue
            if char == "b" and i + 1 < n and source[i + 1] == "'":
                char_end = read_char_literal(i + 1, i, line)
                if char_end is not None:
                    i = char_end
                    continue
            if char == "r" and i + 2 < n and source[i + 1] == "#" and _is_ident_start(source[i + 2]):
                j = i + 3
                while j < n and _is_ident_part(source[j]):
                    j += 1
                tokens.append(_Tok("id", source[i:j], line, i, j))
                i = j
                continue

        if char == '"':
            i = read_string(i, i, line)
            continue
        if char == "'":
            start_line = line
            char_end = read_char_literal(i, i, start_line)
            if char_end is not None:
                i = char_end
                continue
            j = i + 1
            if j < n and _is_ident_start(source[j]):
                j += 1
                while j < n and _is_ident_part(source[j]):
                    j += 1
                tokens.append(_Tok("lifetime", source[i:j], start_line, i, j))
                i = j
                continue
            tokens.append(_Tok("punct", "'", start_line, i, i + 1))
            i += 1
            continue
        if _is_ident_start(char):
            j = i + 1
            while j < n and _is_ident_part(source[j]):
                j += 1
            tokens.append(_Tok("id", source[i:j], line, i, j))
            i = j
            continue
        if char.isdigit():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in "_."):
                j += 1
            tokens.append(_Tok("number", source[i:j], line, i, j))
            i = j
            continue
        if char == ":" and i + 1 < n and source[i + 1] == ":":
            tokens.append(_Tok("punct", "::", line, i, i + 2))
            i += 2
            continue
        tokens.append(_Tok("punct", char, line, i, i + 1))
        i += 1
    return tokens


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _append_use_result(results: list[str], segments: list[str]) -> None:
    segs = list(segments)
    if len(segs) > 1 and segs[-1] == "self":
        segs = segs[:-1]
    if segs and segs[-1] == "*":
        segs = segs[:-1]
    if segs:
        results.append("::".join(segs))


def _parse_use_paths(tokens: list[_Tok], start_index: int) -> tuple[list[str], int]:
    """Parse a Rust ``use`` tree after the ``use`` keyword."""
    n = len(tokens)
    results: list[str] = []

    def parse_tree(index: int, prefix: list[str]) -> int:
        if index < n and tokens[index].kind == "punct" and tokens[index].value == "::":
            index += 1
        if index >= n:
            return index
        tok = tokens[index]
        if tok.kind == "punct" and tok.value == "{":
            index += 1
            while index < n:
                cur = tokens[index]
                if cur.kind == "punct" and cur.value == "}":
                    return index + 1
                if cur.kind == "punct" and cur.value in (",", ";"):
                    if cur.value == ";":
                        return index
                    index += 1
                    continue
                new_index = parse_tree(index, prefix)
                if new_index <= index:
                    index += 1
                    continue
                index = new_index
                if index < n and tokens[index].kind == "punct" and tokens[index].value == ",":
                    index += 1
            return index
        if tok.kind == "punct" and tok.value == "*":
            _append_use_result(results, [*prefix, "*"])
            return index + 1
        if tok.kind == "id":
            segments = [*prefix, tok.value]
            index += 1
            if index < n and tokens[index].kind == "punct" and tokens[index].value == "::":
                index = parse_tree(index + 1, segments)
            else:
                _append_use_result(results, segments)
            if index < n and tokens[index].kind == "id" and tokens[index].value == "as":
                index += 2
            return index
        return index

    end_index = parse_tree(start_index, [])
    if end_index < n and tokens[end_index].kind == "punct" and tokens[end_index].value == ";":
        end_index += 1
    return list(dict.fromkeys(results)), end_index


def _rust_module_dir(path: str) -> str:
    normalized = normalize_rel_path(path)
    directory = posixpath.dirname(normalized)
    stem = posixpath.splitext(posixpath.basename(normalized))[0]
    if stem in ("lib", "main", "mod"):
        return directory
    return f"{directory}/{stem}" if directory else stem


def _rust_mod_relative_base(path: str, module_name: str) -> str:
    module_dir = _rust_module_dir(path)
    return f"{module_dir}/{module_name}" if module_dir else module_name


def _rust_use_relative_base(path: str, target: str) -> str | None:
    segments = target.split("::")
    if not segments or segments[0] not in ("self", "super"):
        return None
    parents = [part for part in _rust_module_dir(path).split("/") if part]
    index = 0
    if segments[0] == "super":
        while index < len(segments) and segments[index] == "super":
            if not parents:
                return None
            parents = parents[:-1]
            index += 1
        rest = segments[index:]
    else:
        rest = segments[1:]
    if rest and rest[-1] == "self":
        rest = rest[:-1]
    full = [*parents, *(part for part in rest if part != "*")]
    if not full:
        return None
    return "/".join(full)


class RustImportAdapter:
    """Extract ``use``, ``mod`` and ``extern crate`` references from Rust source."""

    name = "rust"
    extensions = frozenset({".rs"})

    def extract(self, source: str, path: str) -> list[ImportReference]:
        rel_path = normalize_rel_path(path)
        tokens = _tokenize(source)
        count = len(tokens)
        refs: list[ImportReference] = []
        index = 0
        while index < count:
            tok = tokens[index]
            prev = tokens[index - 1] if index > 0 else None
            prev_is_hash = prev is not None and prev.kind == "punct" and prev.value == "#"

            if tok.kind == "id" and tok.value == "use" and not prev_is_hash:
                paths, end_index = _parse_use_paths(tokens, index + 1)
                if end_index <= index:
                    end_index = index + 1
                if paths:
                    last = tokens[min(end_index, count) - 1]
                    raw = _collapse(source[tok.start : last.end])
                    for target in paths:
                        relative_base = _rust_use_relative_base(rel_path, target)
                        refs.append(
                            ImportReference(
                                language="rust",
                                file=rel_path,
                                line=tok.line,
                                raw=raw,
                                target=target,
                                kind="use",
                                relative=relative_base is not None,
                                relative_base=relative_base,
                            )
                        )
                index = max(end_index, index + 1)
                continue

            if tok.kind == "id" and tok.value == "mod" and not prev_is_hash:
                if (
                    index + 2 < count
                    and tokens[index + 1].kind == "id"
                    and tokens[index + 2].kind == "punct"
                    and tokens[index + 2].value == ";"
                ):
                    module_name = tokens[index + 1].value
                    last = tokens[index + 2]
                    refs.append(
                        ImportReference(
                            language="rust",
                            file=rel_path,
                            line=tok.line,
                            raw=_collapse(source[tok.start : last.end]),
                            target=module_name,
                            kind="mod",
                            relative=True,
                            relative_base=_rust_mod_relative_base(rel_path, module_name),
                        )
                    )
                    index += 3
                    continue

            if (
                tok.kind == "id"
                and tok.value == "extern"
                and index + 2 < count
                and tokens[index + 1].kind == "id"
                and tokens[index + 1].value == "crate"
                and tokens[index + 2].kind == "id"
            ):
                crate_name = tokens[index + 2].value
                j = index + 3
                last = tokens[index + 2]
                if j + 1 < count and tokens[j].kind == "id" and tokens[j].value == "as" and tokens[j + 1].kind == "id":
                    last = tokens[j + 1]
                    j += 2
                if j < count and tokens[j].kind == "punct" and tokens[j].value == ";":
                    last = tokens[j]
                    j += 1
                refs.append(
                    ImportReference(
                        language="rust",
                        file=rel_path,
                        line=tok.line,
                        raw=_collapse(source[tok.start : last.end]),
                        target=crate_name,
                        kind="extern-crate",
                    )
                )
                index = max(j, index + 1)
                continue

            index += 1

        refs.sort(key=lambda ref: (ref.line, ref.target, ref.kind))
        return refs
