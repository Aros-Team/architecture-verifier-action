"""Python import adapter built on the standard library ``ast`` parser.

Supported:
* ``import a``, ``import a.b as c`` (one reference per imported module)
* ``from a.b import c`` (target ``a.b``; names are not expanded)
* relative imports ``from . import x`` / ``from .billing import y`` /
  ``from ..shared import z`` (resolved against the source file path)

Limitations: only syntactically valid Python for the running interpreter is
parsed (syntax errors raise ``ImportParseError`` and the calling rule becomes
``NOT_VERIFIABLE``); imports created dynamically via ``importlib`` or
``__import__`` are not detected.
"""

from __future__ import annotations

import ast
import posixpath

from architecture_verifier.errors import ImportParseError
from architecture_verifier.identification.globs import normalize_rel_path
from architecture_verifier.inspectors.imports.base import ImportReference


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _package_dir(path: str, level: int) -> str | None:
    """Directory reached by a relative import of ``level`` (1 = current dir)."""
    directory = posixpath.dirname(normalize_rel_path(path))
    parts = [part for part in directory.split("/") if part]
    ups = level - 1
    if ups == 0:
        return "/".join(parts)
    if ups >= len(parts):
        return None
    return "/".join(parts[:-ups])


def _join(*parts: str) -> str:
    return "/".join(part for part in parts if part)


class PythonImportAdapter:
    """Extract imports from Python source using ``ast``."""

    name = "python"
    extensions = frozenset({".py", ".pyi"})

    def extract(self, source: str, path: str) -> list[ImportReference]:
        rel_path = normalize_rel_path(path)
        try:
            tree = ast.parse(source, filename=rel_path)
        except SyntaxError as exc:
            raise ImportParseError(f"Python syntax error: {exc.msg}", line=exc.lineno) from exc

        refs: list[ImportReference] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                raw = _collapse(ast.get_source_segment(source, node) or f"import {node.names[0].name}")
                for alias in node.names:
                    refs.append(
                        ImportReference(
                            language="python",
                            file=rel_path,
                            line=node.lineno,
                            raw=raw,
                            target=alias.name,
                            kind="import",
                        )
                    )
            elif isinstance(node, ast.ImportFrom):
                refs.extend(self._from_import(node, source, rel_path))
        refs.sort(key=lambda ref: (ref.line, ref.target))
        return refs

    def _from_import(self, node: ast.ImportFrom, source: str, rel_path: str) -> list[ImportReference]:
        raw = _collapse(ast.get_source_segment(source, node) or f"from {node.module or ''} import ...")
        if node.level == 0:
            if not node.module:
                return []
            return [
                ImportReference(
                    language="python",
                    file=rel_path,
                    line=node.lineno,
                    raw=raw,
                    target=node.module,
                    kind="from-import",
                )
            ]

        package = _package_dir(rel_path, node.level)
        if node.module:
            base = _join(package, node.module.replace(".", "/")) if package is not None else None
            return [
                ImportReference(
                    language="python",
                    file=rel_path,
                    line=node.lineno,
                    raw=raw,
                    target="." * node.level + node.module,
                    kind="from-import",
                    relative=True,
                    relative_base=base,
                    fallback_base=package if package else None,
                )
            ]

        # ``from . import a, b``: each name may be a submodule or an attribute
        # of the package ``__init__``; fallback_base covers the attribute case.
        results: list[ImportReference] = []
        for alias in node.names:
            if alias.name == "*":
                base = package
            else:
                base = _join(package, alias.name) if package is not None else None
            results.append(
                ImportReference(
                    language="python",
                    file=rel_path,
                    line=node.lineno,
                    raw=raw,
                    target="." * node.level + alias.name,
                    kind="from-import",
                    relative=True,
                    relative_base=base,
                    fallback_base=package if package else None,
                )
            )
        return results
