"""Language import adapters and the adapter registry."""

from architecture_verifier.inspectors.imports.base import ImportAdapter, ImportReference
from architecture_verifier.inspectors.imports.java import JavaImportAdapter
from architecture_verifier.inspectors.imports.javascript import JavaScriptImportAdapter
from architecture_verifier.inspectors.imports.python import PythonImportAdapter
from architecture_verifier.inspectors.imports.registry import ImportAdapterRegistry, default_import_adapters
from architecture_verifier.inspectors.imports.rust import RustImportAdapter

__all__ = [
    "ImportAdapter",
    "ImportAdapterRegistry",
    "ImportReference",
    "JavaImportAdapter",
    "JavaScriptImportAdapter",
    "PythonImportAdapter",
    "RustImportAdapter",
    "default_import_adapters",
]
