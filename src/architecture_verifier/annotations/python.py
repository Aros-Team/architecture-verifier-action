"""Python annotation adapter built on stdlib ``tokenize`` and ``ast``.

Recognized tests: module-level and class-level ``def test_*`` functions,
including ``async def test_*`` (pytest collection convention). Comments are
extracted with ``tokenize`` so markers inside string literals and docstrings
are ignored. Decorators above a test are part of its header; a rule annotation
may sit above the decorators.
"""

from __future__ import annotations

import ast
import io
import tokenize

from architecture_verifier.annotations.base import (
    AnnotationFileScan,
    AnnotationParseError,
    Comment,
    TestDeclaration,
)
from architecture_verifier.identification.globs import normalize_rel_path


class PythonAnnotationAdapter:
    name = "python"
    extensions = frozenset({".py", ".pyi"})

    def extract(self, source: str, path: str) -> AnnotationFileScan:
        rel_path = normalize_rel_path(path)
        lines = source.splitlines()
        comments: list[Comment] = []
        try:
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if token.type != tokenize.COMMENT:
                    continue
                line_no = token.start[0]
                prefix = lines[line_no - 1][: token.start[1]] if line_no <= len(lines) else ""
                text = token.string[1:] if token.string.startswith("#") else token.string
                comments.append(
                    Comment(
                        text=text,
                        start_line=line_no,
                        end_line=line_no,
                        whole_line=prefix.strip() == "",
                    )
                )
        except tokenize.TokenError as exc:
            line = exc.args[1][0] if len(exc.args) > 1 and isinstance(exc.args[1], tuple) else None
            raise AnnotationParseError(f"Python tokenize error: {exc.args[0]}", line=line) from exc
        except IndentationError as exc:
            raise AnnotationParseError(f"Python indentation error: {exc.msg}", line=exc.lineno) from exc

        try:
            tree = ast.parse(source, filename=rel_path)
        except SyntaxError as exc:
            raise AnnotationParseError(f"Python syntax error: {exc.msg}", line=exc.lineno) from exc

        tests: list[TestDeclaration] = []

        def visit_body(body: list[ast.stmt], class_stack: list[str]) -> None:
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not node.name.startswith("test_"):
                        continue
                    decorator_lines = [decorator.lineno for decorator in node.decorator_list]
                    header_line = min([node.lineno, *decorator_lines])
                    class_name = ".".join(class_stack) if class_stack else None
                    qualified_name = ".".join([*class_stack, node.name]) if class_stack else node.name
                    identity = f"{rel_path}::{qualified_name}"
                    tests.append(
                        TestDeclaration(
                            file=rel_path,
                            line=node.lineno,
                            header_line=header_line,
                            name=node.name,
                            identity=identity,
                            language="python",
                            framework="pytest",
                            suite=tuple(class_stack),
                            class_name=class_name,
                            full_name=qualified_name,
                        )
                    )
                elif isinstance(node, ast.ClassDef):
                    visit_body(node.body, [*class_stack, node.name])

        visit_body(tree.body, [])
        return AnnotationFileScan(comments=tuple(comments), tests=tuple(tests))
