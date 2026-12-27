"""Path glob semantics used by identification conventions.

Rules (documented so users and tests share one definition):

* Paths are relative to the inspected target root, use ``/`` separators, and
  have no leading ``./``.
* ``*`` matches any run of characters inside one path segment.
* ``?`` matches one character inside one path segment.
* ``[abc]`` / ``[!abc]`` are character classes inside one segment.
* ``**`` is only special as a whole segment:
  - leading/middle ``**/`` matches zero or more directory segments;
  - trailing ``/**`` matches one or more characters after the slash
    (everything inside that directory, not the directory entry itself);
  - a bare ``**`` matches every path.
* Matching is case-sensitive. Patterns use POSIX separators on every platform.
"""

from __future__ import annotations

import re
from functools import lru_cache


def normalize_rel_path(path: str) -> str:
    """Normalize a target-relative path to POSIX form without leading ``./``."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _segment_regex(segment: str) -> str:
    out: list[str] = []
    index = 0
    length = len(segment)
    while index < length:
        char = segment[index]
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = segment.find("]", index + 1)
            if end == -1:
                out.append(re.escape(char))
            else:
                body = segment[index + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                body = body.replace("\\", "\\\\")
                out.append(f"[{body}]")
                index = end
        else:
            out.append(re.escape(char))
        index += 1
    return "".join(out)


@lru_cache(maxsize=512)
def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a glob pattern to a regular expression (see module docstring)."""
    normalized = normalize_rel_path(pattern.strip())
    if not normalized:
        return re.compile(r"^$")
    segments = normalized.split("/")
    out: list[str] = ["^"]
    last_index = len(segments) - 1
    for index, segment in enumerate(segments):
        if segment == "**":
            if index == last_index:
                out.append(".*")
            else:
                out.append("(?:[^/]+/)*")
        else:
            out.append(_segment_regex(segment))
            if index < last_index:
                out.append("/")
    out.append("$")
    return re.compile("".join(out))


def match_glob(path: str, pattern: str) -> bool:
    """Return True when ``path`` matches ``pattern`` under the documented semantics."""
    return compile_glob(pattern).match(normalize_rel_path(path)) is not None


def matches_any(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    normalized = normalize_rel_path(path)
    return any(match_glob(normalized, pattern) for pattern in patterns)
