"""Registry mapping file extensions to import adapters."""

from __future__ import annotations

import posixpath
from collections.abc import Iterable

from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportAdapter
from architecture_verifier.inspectors.imports.java import JavaImportAdapter
from architecture_verifier.inspectors.imports.javascript import JavaScriptImportAdapter
from architecture_verifier.inspectors.imports.python import PythonImportAdapter
from architecture_verifier.inspectors.imports.rust import RustImportAdapter


def default_import_adapters() -> tuple[ImportAdapter, ...]:
    return (
        PythonImportAdapter(),
        JavaScriptImportAdapter(),
        JavaImportAdapter(),
        RustImportAdapter(),
    )


class ImportAdapterRegistry:
    """Extension-based lookup of language import adapters.

    Phase 2 can add adapters by passing extra instances to the constructor or
    calling :meth:`register` before verification.
    """

    def __init__(self, adapters: Iterable[ImportAdapter] | None = None) -> None:
        self._by_extension: dict[str, ImportAdapter] = {}
        for adapter in adapters if adapters is not None else default_import_adapters():
            self.register(adapter)

    def register(self, adapter: ImportAdapter) -> None:
        for extension in adapter.extensions:
            self._by_extension.setdefault(extension.lower(), adapter)

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset(self._by_extension)

    def adapter_for(self, path: str) -> ImportAdapter | None:
        normalized = normalize_rel_path(path)
        extension = posixpath.splitext(normalized)[1].lower()
        return self._by_extension.get(extension)
