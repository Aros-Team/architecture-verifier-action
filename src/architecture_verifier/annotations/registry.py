"""Registry mapping source extensions to annotation adapters."""

from __future__ import annotations

import posixpath
from collections.abc import Iterable

from architecture_verifier.annotations.base import AnnotationAdapter
from architecture_verifier.annotations.java import JavaAnnotationAdapter
from architecture_verifier.annotations.javascript import JavaScriptAnnotationAdapter
from architecture_verifier.annotations.python import PythonAnnotationAdapter
from architecture_verifier.annotations.rust import RustAnnotationAdapter
from architecture_verifier.identification.globs import normalize_rel_path


def default_annotation_adapters() -> tuple[AnnotationAdapter, ...]:
    return (
        PythonAnnotationAdapter(),
        JavaScriptAnnotationAdapter(),
        JavaAnnotationAdapter(),
        RustAnnotationAdapter(),
    )


class AnnotationAdapterRegistry:
    """Extension-based lookup of language-aware annotation adapters."""

    def __init__(self, adapters: Iterable[AnnotationAdapter] | None = None) -> None:
        self._by_extension: dict[str, AnnotationAdapter] = {}
        for adapter in adapters if adapters is not None else default_annotation_adapters():
            self.register(adapter)

    def register(self, adapter: AnnotationAdapter) -> None:
        for extension in adapter.extensions:
            self._by_extension.setdefault(extension.lower(), adapter)

    def adapter_for(self, path: str) -> AnnotationAdapter | None:
        normalized = normalize_rel_path(path)
        return self._by_extension.get(posixpath.splitext(normalized)[1].lower())
