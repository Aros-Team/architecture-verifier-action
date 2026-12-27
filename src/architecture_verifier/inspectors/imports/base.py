"""Common protocol and normalized model for language import adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ImportReference:
    """One imported module/target extracted from a source file.

    ``target`` is the normalized import string used for prefix matching against
    ``identification.yaml`` ``import_prefixes`` (for example ``orders.sender``,
    ``@/modules/orders/api``, ``com.example.orders.Service``,
    ``crate::orders::service``).

    Relative imports (Python relative imports, JS/TS ``./`` and ``../``
    specifiers, Rust ``self::``/``super::``/``mod``) additionally set
    ``relative_base``: a normalized target-relative path without extension used
    by the resolver to locate the target file. ``fallback_base`` is an optional
    package directory tried when no file matches ``relative_base`` (Python
    ``from . import NAME`` / attribute imports).
    """

    language: str
    file: str
    line: int
    raw: str
    target: str
    kind: str
    relative: bool = False
    relative_base: str | None = None
    fallback_base: str | None = None


class ImportAdapter(Protocol):
    """Language-aware extractor of import references."""

    name: str
    extensions: frozenset[str]

    def extract(self, source: str, path: str) -> list[ImportReference]:
        """Extract imports from ``source`` (``path`` is target-relative POSIX).

        Implementations must not execute code. They raise
        :class:`architecture_verifier.errors.ImportParseError` when the file
        cannot be parsed.
        """
        ...
