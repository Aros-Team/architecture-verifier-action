from __future__ import annotations

from pathlib import Path

import pytest

from architecture_verifier.core.models import DiagnosticCode
from architecture_verifier.identification import (
    AnnotationValue,
    IdentificationResolver,
    SourceAnnotations,
    StaticAnnotationSource,
    match_glob,
    normalize_rel_path,
)
from architecture_verifier.identification.resolver import prefix_matches
from architecture_verifier.inspectors.imports import (
    ImportReference,
    JavaScriptImportAdapter,
    PythonImportAdapter,
)
from architecture_verifier.model.architecture import (
    ArchitectureModel,
    IdentificationConventions,
    MappingConventions,
)
from architecture_verifier.parser import load_architecture
from tests.helpers import ARCH_EXAMPLE, write_files


def make_resolver(
    model: ArchitectureModel,
    target_root: Path,
    annotations: StaticAnnotationSource | None = None,
) -> IdentificationResolver:
    return IdentificationResolver(
        model.identification,
        target_root,
        known_module_ids=model.module_ids,
        known_layer_ids=model.layer_ids,
        annotations=annotations,
        module_layers={module_id: module.layer for module_id, module in model.modules.items()},
    )


def make_ref(
    target: str,
    *,
    file: str = "src/orders/service.py",
    language: str = "python",
    relative: bool = False,
    relative_base: str | None = None,
    fallback_base: str | None = None,
) -> ImportReference:
    return ImportReference(
        language=language,
        file=file,
        line=1,
        raw=f"import {target}",
        target=target,
        kind="import",
        relative=relative,
        relative_base=relative_base,
        fallback_base=fallback_base,
    )


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/orders/service.py", "src/orders/**", True),
        ("src/orders/nested/deep/service.py", "src/orders/**", True),
        ("src/orders2/service.py", "src/orders/**", False),
        ("src/orders", "src/orders/**", False),
        ("node_modules/pkg/index.js", "**/node_modules/**", True),
        ("web/node_modules/pkg/index.js", "**/node_modules/**", True),
        ("web/anode_modules/pkg/index.js", "**/node_modules/**", False),
        ("main.py", "*.py", True),
        ("pkg/main.py", "*.py", False),
        ("main.py", "**/*.py", True),
        ("pkg/sub/main.py", "**/*.py", True),
        ("src/test/java/com/example/orders/FooTest.java", "src/test/java/**/orders/**", True),
        ("src/test/java/orders/FooTest.java", "src/test/java/**/orders/**", True),
        ("src/test/java/com/example/billing/FooTest.java", "src/test/java/**/orders/**", False),
        ("src/orders/a.py", "src/orders/?.py", True),
        ("src/orders/ab.py", "src/orders/?.py", False),
        ("src/orders/a.py", "src/orders/[ab].py", True),
        ("src/orders/c.py", "src/orders/[!ab].py", True),
        ("./src/orders/service.py", "src/orders/**", True),
        ("src\\orders\\service.py", "src/orders/**", True),
    ],
)
def test_glob_semantics(path: str, pattern: str, expected: bool) -> None:
    assert match_glob(path, pattern) is expected


def test_normalize_rel_path() -> None:
    assert normalize_rel_path("./src/orders/service.py") == "src/orders/service.py"
    assert normalize_rel_path("src\\orders\\service.py") == "src/orders/service.py"


def test_identify_file_by_conventions(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    orders = resolver.identify("src/orders/service.py")
    assert orders.module_id == "orders"
    assert orders.layer_id == "application"
    assert orders.module_candidates == frozenset({"orders"})
    assert orders.layer_candidates == frozenset({"application"})
    assert not orders.module_conflict and not orders.layer_conflict
    assert resolver.identify("./src/notifications/sender.py").module_id == "notifications"
    assert resolver.identify("src/catalog/service.py").layer_id == "domain"
    unclassified = resolver.identify("README.md")
    assert unclassified.module_id is None
    assert unclassified.layer_id is None
    assert not unclassified.module_conflict and not unclassified.layer_conflict
    assert unclassified.module_candidates == frozenset()
    assert resolver.diagnostics() == []


def test_exclude_globs(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    assert resolver.is_excluded("web/node_modules/pkg/index.js")
    assert resolver.is_excluded("target/debug/main.rs")
    assert resolver.is_excluded("dist/bundle.js")
    assert not resolver.is_excluded("src/orders/service.py")


def test_annotation_consistent_with_convention(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    annotations = StaticAnnotationSource(
        {
            "src/orders/service.py": SourceAnnotations(
                modules=(AnnotationValue("orders", line=1),),
                layers=(AnnotationValue("application", line=2),),
            )
        }
    )
    resolver = make_resolver(model, tmp_path, annotations)
    ident = resolver.identify("src/orders/service.py")
    assert ident.module_id == "orders"
    assert ident.layer_id == "application"
    assert not ident.module_conflict and not ident.layer_conflict
    assert resolver.diagnostics() == []


def test_convention_vs_annotation_conflict(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    annotations = StaticAnnotationSource(
        {"src/orders/service.py": SourceAnnotations(modules=(AnnotationValue("billing", line=3),))}
    )
    resolver = make_resolver(model, tmp_path, annotations)
    ident = resolver.identify("src/orders/service.py")
    assert ident.module_id is None
    assert ident.module_conflict is True
    assert ident.module_candidates == frozenset({"orders", "billing"})
    assert ident.layer_id == "application"
    diagnostics = resolver.diagnostics()
    assert len(diagnostics) == 1
    diagnostic = diagnostics[0]
    assert diagnostic.code == DiagnosticCode.IDENTIFICATION_CONFLICT
    assert diagnostic.severity == "warning"
    assert diagnostic.resource.path == "src/orders/service.py"
    assert diagnostic.evidence["dimension"] == "module"
    assert diagnostic.evidence["conventions"] == ["orders"]
    assert diagnostic.evidence["annotations"] == [{"value": "billing", "line": 3}]


def test_multiple_module_annotations_conflict(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    annotations = StaticAnnotationSource(
        {
            "lib/custom.py": SourceAnnotations(
                modules=(AnnotationValue("orders", line=1), AnnotationValue("orders", line=2))
            )
        }
    )
    resolver = make_resolver(model, tmp_path, annotations)
    ident = resolver.identify("lib/custom.py")
    assert ident.module_id is None
    assert ident.module_conflict is True
    assert ident.module_candidates == frozenset({"orders"})
    assert resolver.diagnostics()[0].code == DiagnosticCode.IDENTIFICATION_CONFLICT


def test_annotation_only_identification(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    annotations = StaticAnnotationSource(
        {
            "lib/custom.py": SourceAnnotations(
                modules=(AnnotationValue("catalog", line=1),),
                layers=(AnnotationValue("domain", line=2),),
            )
        }
    )
    resolver = make_resolver(model, tmp_path, annotations)
    ident = resolver.identify("lib/custom.py")
    assert ident.module_id == "catalog"
    assert ident.layer_id == "domain"
    assert not ident.module_conflict and not ident.layer_conflict


def test_unknown_annotation_values(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    annotations = StaticAnnotationSource(
        {"src/orders/service.py": SourceAnnotations(modules=(AnnotationValue("ghost", line=4),))}
    )
    resolver = make_resolver(model, tmp_path, annotations)
    ident = resolver.identify("src/orders/service.py")
    assert ident.module_id is None
    assert ident.module_conflict is True
    assert "orders" in ident.module_candidates
    codes = [diagnostic.code for diagnostic in resolver.diagnostics()]
    assert DiagnosticCode.INVALID_ANNOTATION in codes
    assert DiagnosticCode.IDENTIFICATION_CONFLICT in codes
    invalid = next(d for d in resolver.diagnostics() if d.code == DiagnosticCode.INVALID_ANNOTATION)
    assert invalid.resource.line == 4
    assert invalid.evidence["value"] == "ghost"


def test_overlapping_convention_paths_conflict(tmp_path: Path) -> None:
    conventions = IdentificationConventions(
        modules={
            "orders": MappingConventions(paths=("src/shared/**",)),
            "billing": MappingConventions(paths=("src/shared/**",)),
        }
    )
    resolver = IdentificationResolver(
        conventions,
        tmp_path,
        known_module_ids={"orders", "billing"},
        known_layer_ids=set(),
    )
    ident = resolver.identify("src/shared/x.py")
    assert ident.module_id is None
    assert ident.module_conflict is True
    assert ident.module_candidates == frozenset({"orders", "billing"})
    assert resolver.diagnostics()[0].code == DiagnosticCode.IDENTIFICATION_CONFLICT


@pytest.mark.parametrize(
    ("target", "prefix", "expected"),
    [
        ("notifications.sender", "notifications", True),
        ("notifications", "notifications", True),
        ("notifications2.sender", "notifications", False),
        ("orders-api", "orders", False),
        ("@/modules/orders/api", "@/modules/orders", True),
        ("@/modules/orders2/api", "@/modules/orders", False),
        ("com.example.orders.Service", "com.example.orders", True),
        ("com.example.ordersX.Service", "com.example.orders", False),
        ("crate::notifications::sender", "crate::notifications", True),
        ("crate::notificationsX", "crate::notifications", False),
        ("anything", "", False),
    ],
)
def test_prefix_matches_boundaries(target: str, prefix: str, expected: bool) -> None:
    assert prefix_matches(target, prefix) is expected


def test_resolve_absolute_python_to_file_identifies_module_and_layer(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "src/billing/invoices.py": "",
            "src/catalog/service.py": "",
            "src/notifications/sender.py": "",
        },
    )
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    resolution = resolver.resolve_import(make_ref("billing.invoices", file="src/catalog/service.py"))
    assert resolution.target_path == "src/billing/invoices.py"
    assert resolution.module_id == "billing"
    assert resolution.layer_id == "application"
    assert not resolution.module_conflict and not resolution.layer_conflict


def test_resolve_absolute_prefix_and_module_layer_fallback(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    resolution = resolver.resolve_import(
        make_ref("@/modules/notifications/api", file="src/orders/web/app.ts", language="typescript")
    )
    assert resolution.module_id == "notifications"
    assert resolution.layer_id == "infrastructure"
    assert resolution.layer_candidates == frozenset({"infrastructure"})
    assert resolution.target_path is None
    assert resolver.diagnostics() == []


def test_resolve_absolute_js_prefix_layer_directly(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    resolution = resolver.resolve_import(make_ref("application.jobs.run", file="src/orders/web/app.ts"))
    assert resolution.layer_id == "application"
    assert resolution.module_id is None


def test_resolve_relative_python_import_to_file(tmp_path: Path) -> None:
    write_files(tmp_path, {"src/notifications/sender.py": "", "src/orders/service.py": ""})
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    refs = PythonImportAdapter().extract("from ..notifications.sender import send\n", "src/orders/service.py")
    assert len(refs) == 1
    resolution = resolver.resolve_import(refs[0])
    assert resolution.target_path == "src/notifications/sender.py"
    assert resolution.module_id == "notifications"
    assert resolution.layer_id == "infrastructure"


def test_resolve_relative_js_import_to_file(tmp_path: Path) -> None:
    write_files(tmp_path, {"src/notifications/api.ts": "", "src/orders/web/app.ts": ""})
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    refs = JavaScriptImportAdapter().extract("import { api } from '../../notifications/api';\n", "src/orders/web/app.ts")
    assert len(refs) == 1
    assert refs[0].relative is True
    assert refs[0].relative_base == "src/notifications/api"
    resolution = resolver.resolve_import(refs[0])
    assert resolution.target_path == "src/notifications/api.ts"
    assert resolution.module_id == "notifications"
    assert resolution.layer_id == "infrastructure"


def test_resolve_relative_lexical_fallback_for_missing_file(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    ref = make_ref(
        ".generated",
        file="src/orders/service.py",
        relative=True,
        relative_base="src/notifications/generated/sender",
    )
    resolution = resolver.resolve_import(ref)
    assert resolution.target_path is None
    assert resolution.module_id == "notifications"
    assert resolution.layer_id == "infrastructure"


def test_resolve_relative_outside_root_is_unresolved(tmp_path: Path) -> None:
    model = load_architecture(ARCH_EXAMPLE)
    resolver = make_resolver(model, tmp_path)
    ref = make_ref("..outside", relative=True, relative_base="../outside")
    resolution = resolver.resolve_import(ref)
    assert resolution.module_id is None
    assert resolution.layer_id is None
    assert not resolution.module_conflict


def test_resolve_ambiguous_import_prefixes(tmp_path: Path) -> None:
    conventions = IdentificationConventions(
        modules={
            "orders": MappingConventions(paths=("src/orders/**",), import_prefixes=("shared",)),
            "billing": MappingConventions(paths=("src/billing/**",), import_prefixes=("shared",)),
        }
    )
    resolver = IdentificationResolver(
        conventions,
        tmp_path,
        known_module_ids={"orders", "billing"},
        known_layer_ids=set(),
    )
    resolution = resolver.resolve_import(make_ref("shared.utils"))
    assert resolution.module_id is None
    assert resolution.module_conflict is True
    assert resolution.module_candidates == frozenset({"orders", "billing"})
    diagnostic = resolver.diagnostics()[0]
    assert diagnostic.code == DiagnosticCode.IDENTIFICATION_CONFLICT
    assert diagnostic.resource.path == "src/orders/service.py"
    assert diagnostic.resource.line == 1
    assert diagnostic.evidence["candidates"] == ["billing", "orders"]


def test_resolve_longest_prefix_wins(tmp_path: Path) -> None:
    conventions = IdentificationConventions(
        modules={
            "base": MappingConventions(paths=("src/base/**",), import_prefixes=("com.example",)),
            "billing": MappingConventions(paths=("src/billing/**",), import_prefixes=("com.example.billing",)),
        }
    )
    resolver = IdentificationResolver(
        conventions,
        tmp_path,
        known_module_ids={"base", "billing"},
        known_layer_ids=set(),
    )
    resolution = resolver.resolve_import(make_ref("com.example.billing.Service", language="java"))
    assert resolution.module_id == "billing"
    assert resolution.module_candidates == frozenset({"billing"})
    assert not resolution.module_conflict


def test_prefix_and_file_identification_disagree(tmp_path: Path) -> None:
    write_files(tmp_path, {"src/billing/invoices.py": ""})
    conventions = IdentificationConventions(
        modules={
            "orders": MappingConventions(paths=("src/orders/**",), import_prefixes=("billing",)),
            "billing": MappingConventions(paths=("src/billing/**",), import_prefixes=()),
        }
    )
    resolver = IdentificationResolver(
        conventions,
        tmp_path,
        known_module_ids={"orders", "billing"},
        known_layer_ids=set(),
    )
    resolution = resolver.resolve_import(make_ref("billing.invoices", file="src/catalog/service.py"))
    assert resolution.module_conflict is True
    assert resolution.module_id is None
    messages = "\n".join(d.message for d in resolver.diagnostics())
    assert "import_prefixes -> 'orders'" in messages
    assert "resolved target -> 'billing'" in messages


def test_absolute_target_file_ambiguity(tmp_path: Path) -> None:
    write_files(tmp_path, {"billing/invoices.py": "", "src/billing/invoices.py": ""})
    conventions = IdentificationConventions(
        modules={"billing": MappingConventions(paths=("src/billing/**", "billing/**"))}
    )
    resolver = IdentificationResolver(
        conventions,
        tmp_path,
        known_module_ids={"billing"},
        known_layer_ids=set(),
    )
    resolution = resolver.resolve_import(make_ref("billing.invoices", file="src/orders/service.py"))
    assert resolution.module_conflict is True
    assert resolution.module_id is None
    diagnostic = resolver.diagnostics()[0]
    assert diagnostic.code == DiagnosticCode.IDENTIFICATION_CONFLICT
    assert diagnostic.evidence["dimension"] == "target_file"
    assert diagnostic.evidence["candidates"] == ["billing/invoices.py", "src/billing/invoices.py"]
