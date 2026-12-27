from __future__ import annotations

import pytest

from architecture_verifier.errors import ImportParseError
from architecture_verifier.inspectors.imports import (
    ImportAdapterRegistry,
    ImportReference,
    JavaImportAdapter,
    JavaScriptImportAdapter,
    PythonImportAdapter,
    RustImportAdapter,
)


def test_python_adapter_extracts_imports_and_ignores_strings_and_comments() -> None:
    source = '''"""import fake_in_docstring"""
# import fake_in_comment
import orders.service
import catalog, billing.invoices as inv
from notifications.sender import send_email, other
from . import sibling
from .billing import invoice
from ..shared import util
from ... import too_high
VALUE = "from fake_in_string import x"
'''
    refs = PythonImportAdapter().extract(source, "src/orders/service.py")
    by_target = {ref.target: ref for ref in refs}

    assert set(by_target) == {
        "orders.service",
        "catalog",
        "billing.invoices",
        "notifications.sender",
        ".sibling",
        ".billing",
        "..shared",
        "...too_high",
    }
    assert not any("fake" in target for target in by_target)

    orders = by_target["orders.service"]
    assert orders.language == "python"
    assert orders.kind == "import"
    assert orders.line == 3
    assert orders.raw == "import orders.service"
    assert orders.relative is False
    assert by_target["billing.invoices"].kind == "import"
    assert by_target["billing.invoices"].line == 4
    assert by_target["notifications.sender"].kind == "from-import"
    assert by_target["notifications.sender"].line == 5
    assert by_target["notifications.sender"].relative is False
    assert "send_email" in by_target["notifications.sender"].raw

    sibling = by_target[".sibling"]
    assert sibling.kind == "from-import"
    assert sibling.relative is True
    assert sibling.relative_base == "src/orders/sibling"
    assert sibling.fallback_base == "src/orders"

    billing = by_target[".billing"]
    assert billing.relative is True
    assert billing.relative_base == "src/orders/billing"
    assert billing.fallback_base == "src/orders"

    shared = by_target["..shared"]
    assert shared.relative is True
    assert shared.relative_base == "src/shared"
    assert shared.fallback_base == "src"

    too_high = by_target["...too_high"]
    assert too_high.relative is True
    assert too_high.relative_base is None
    assert too_high.fallback_base is None


def test_python_adapter_multiline_import_raw_is_collapsed() -> None:
    source = "from notifications import (\n    email,\n    sms,\n)\n"
    refs = PythonImportAdapter().extract(source, "src/orders/service.py")
    assert len(refs) == 1
    assert refs[0].target == "notifications"
    assert refs[0].line == 1
    assert "\n" not in refs[0].raw
    assert refs[0].raw == "from notifications import ( email, sms, )"


def test_python_adapter_parse_error_has_line() -> None:
    with pytest.raises(ImportParseError) as excinfo:
        PythonImportAdapter().extract("x = 1\ndef broken(:\n    pass\n", "bad.py")
    assert excinfo.value.line == 2


def test_javascript_adapter_extracts_all_supported_forms() -> None:
    source = '''
// import evil from "comment-pkg";
/* require('block-comment-pkg') */
import defaultExport from "pkg-a";
import * as ns from '@scope/pkg-b';
import { a, b as c } from "./billing/api";
import "./side-effect";
import type { T } from "../types";
import {
  multiA,
  multiB
} from "./multi";
export { x } from "./reexport";
export * from "pkg-c";
export const from = "not-an-import";
const s = "import fake from 'string-pkg'";
const r = /import x from 'regex-pkg'/;
const template = `require('template-pkg') ${require('in-template-expr')}`;
const legacy = require("legacy-pkg");
const dynamic = import("./dynamic");
const meta = import.meta.url;
const obj = { import: 1 };
obj.require("not-a-call-target");
import tsRequire = require("./ts-require");
function f() { return "require('nope')"; }
'''
    adapter = JavaScriptImportAdapter()
    refs = adapter.extract(source, "src/orders/web/app.ts")
    by_target = {ref.target: ref for ref in refs}
    expected = {
        "pkg-a",
        "@scope/pkg-b",
        "./billing/api",
        "./side-effect",
        "../types",
        "./multi",
        "./reexport",
        "pkg-c",
        "legacy-pkg",
        "./dynamic",
        "./ts-require",
    }
    assert set(by_target) == expected
    forbidden = {
        "comment-pkg",
        "block-comment-pkg",
        "not-an-import",
        "string-pkg",
        "regex-pkg",
        "template-pkg",
        "in-template-expr",
        "not-a-call-target",
        "nope",
    }
    assert not (set(by_target) & forbidden)

    assert all(ref.language == "typescript" for ref in refs)
    assert by_target["pkg-a"].kind == "import"
    assert by_target["pkg-a"].relative is False
    assert by_target["./side-effect"].kind == "import"
    assert by_target["./reexport"].kind == "export-from"
    assert by_target["pkg-c"].kind == "export-from"
    assert by_target["legacy-pkg"].kind == "require"
    assert by_target["./dynamic"].kind == "dynamic-import"
    assert by_target["./ts-require"].kind == "require"
    assert by_target["./multi"].kind == "import"
    assert "multiA" in by_target["./multi"].raw

    billing = by_target["./billing/api"]
    assert billing.relative is True
    assert billing.relative_base == "src/orders/web/billing/api"
    assert by_target["../types"].relative_base == "src/orders/types"
    assert by_target["./side-effect"].relative_base == "src/orders/web/side-effect"
    assert by_target["./dynamic"].relative_base == "src/orders/web/dynamic"


def test_javascript_adapter_language_for_js_extension() -> None:
    refs = JavaScriptImportAdapter().extract("import x from './x';\n", "src/a.js")
    assert len(refs) == 1
    assert refs[0].language == "javascript"
    assert refs[0].line == 1
    assert refs[0].relative_base == "src/x"


def test_javascript_adapter_reports_unterminated_block_comment() -> None:
    with pytest.raises(ImportParseError) as excinfo:
        JavaScriptImportAdapter().extract("const a = 1;\n/* unterminated\n", "a.js")
    assert "Unterminated block comment" in excinfo.value.message
    assert excinfo.value.line == 2


def test_javascript_adapter_reports_unterminated_string() -> None:
    with pytest.raises(ImportParseError):
        JavaScriptImportAdapter().extract("const a = 'unterminated;\n", "a.js")


def test_javascript_adapter_handles_template_literal_without_false_imports() -> None:
    source = "const t = `import x from 'fake' ${'nested'} require('fake2')`;\nimport real from 'real-pkg';\n"
    refs = JavaScriptImportAdapter().extract(source, "a.ts")
    assert [ref.target for ref in refs] == ["real-pkg"]


def test_java_adapter_extracts_imports_and_ignores_comments_strings_text_blocks() -> None:
    source = '''package com.example.orders;

// import com.example.comment.Bad;
/* import com.example.block.Bad; */
import com.example.billing.InvoiceService;
import com.example.notifications.*;
import static com.example.billing.Util.helper;
import java.util.List;

public class Service {
    String s = "import com.example.string.Bad;";
    String t = """
        import com.example.textblock.Bad;
        """;
    char quote = '\\'';
}
'''
    refs = JavaImportAdapter().extract(source, "src/main/java/com/example/orders/Service.java")
    pairs = [(ref.line, ref.target) for ref in refs]
    assert pairs == [
        (5, "com.example.billing.InvoiceService"),
        (6, "com.example.notifications"),
        (7, "com.example.billing.Util.helper"),
        (8, "java.util.List"),
    ]
    assert all(ref.language == "java" for ref in refs)
    assert all(ref.kind == "import" for ref in refs)
    assert all(ref.relative is False for ref in refs)
    assert refs[1].raw == "import com.example.notifications.*;"
    assert refs[2].raw == "import static com.example.billing.Util.helper;"
    assert not any(".Bad" in ref.target for ref in refs)


def test_java_adapter_reports_unterminated_block_comment() -> None:
    with pytest.raises(ImportParseError):
        JavaImportAdapter().extract("import a.b.C;\n/* never closed\n", "A.java")


def test_rust_adapter_extracts_use_groups_mods_and_extern_crate() -> None:
    source = r'''
// use crate::comment::Bad;
/* use crate::block::Bad; /* nested */ use crate::block::StillBad; */
use crate::notifications::{email, sms};
use crate::billing::{self, invoices::Builder as InvoiceBuilder, *};
use super::billing::Service;
use self::helpers::util;
pub use crate::catalog::Product;
mod local_mod;
mod inline_mod { fn x() {} }
extern crate legacy_crate as legacy;
const S: &str = "use crate::string::Bad;";
const R: &str = r#"use crate::raw::Bad;"#;
const C: char = '\'';
const L: &'static str = "life";
let r#use = 1;
fn f<'a>(x: &'a str) -> &'a str { x }
'''
    refs = RustImportAdapter().extract(source, "src/orders/service.rs")
    targets = {ref.target for ref in refs}
    expected = {
        "crate::notifications::email",
        "crate::notifications::sms",
        "crate::billing",
        "crate::billing::invoices::Builder",
        "super::billing::Service",
        "self::helpers::util",
        "crate::catalog::Product",
        "local_mod",
        "legacy_crate",
    }
    assert targets == expected
    assert not any("Bad" in target for target in targets)
    assert "inline_mod" not in targets
    assert all(ref.language == "rust" for ref in refs)

    by_target = {ref.target: ref for ref in refs if ref.target not in ("crate::notifications::email", "crate::notifications::sms")}
    notifications_refs = [ref for ref in refs if ref.target.startswith("crate::notifications::")]
    assert len(notifications_refs) == 2
    assert all(ref.kind == "use" for ref in notifications_refs)
    assert notifications_refs[0].raw == "use crate::notifications::{email, sms};"
    assert notifications_refs[0].relative is False
    assert notifications_refs[0].line == 4

    billing_refs = [ref for ref in refs if ref.target.startswith("crate::billing")]
    assert {ref.target for ref in billing_refs} == {"crate::billing", "crate::billing::invoices::Builder"}
    assert all(ref.raw == "use crate::billing::{self, invoices::Builder as InvoiceBuilder, *};" for ref in billing_refs)

    super_ref = by_target["super::billing::Service"]
    assert super_ref.relative is True
    assert super_ref.relative_base == "src/orders/billing/Service"
    self_ref = by_target["self::helpers::util"]
    assert self_ref.relative is True
    assert self_ref.relative_base == "src/orders/service/helpers/util"

    catalog_ref = by_target["crate::catalog::Product"]
    assert catalog_ref.raw == "use crate::catalog::Product;"

    mod_ref = by_target["local_mod"]
    assert mod_ref.kind == "mod"
    assert mod_ref.relative is True
    assert mod_ref.relative_base == "src/orders/service/local_mod"
    assert mod_ref.raw == "mod local_mod;"

    extern_ref = by_target["legacy_crate"]
    assert extern_ref.kind == "extern-crate"
    assert extern_ref.relative is False
    assert extern_ref.raw == "extern crate legacy_crate as legacy;"


def test_rust_adapter_nested_use_groups() -> None:
    refs = RustImportAdapter().extract(
        "use crate::{orders::{service, api as a}, billing::*};\nuse ::std::collections::HashMap;\n",
        "src/lib.rs",
    )
    targets = sorted(ref.target for ref in refs)
    assert targets == [
        "crate::billing",
        "crate::orders::api",
        "crate::orders::service",
        "std::collections::HashMap",
    ]


def test_rust_adapter_reports_unterminated_nested_block_comment() -> None:
    with pytest.raises(ImportParseError) as excinfo:
        RustImportAdapter().extract("/* outer /* inner */\n", "src/lib.rs")
    assert "Unterminated block comment" in excinfo.value.message


def test_default_adapter_registry_maps_extensions() -> None:
    registry = ImportAdapterRegistry()
    assert isinstance(registry.adapter_for("a/b.py"), PythonImportAdapter)
    assert isinstance(registry.adapter_for("a/b.tsx"), JavaScriptImportAdapter)
    assert isinstance(registry.adapter_for("a/b.js"), JavaScriptImportAdapter)
    assert isinstance(registry.adapter_for("A.java"), JavaImportAdapter)
    assert isinstance(registry.adapter_for("a/main.rs"), RustImportAdapter)
    assert registry.adapter_for("a/README.md") is None
    assert {".py", ".ts", ".tsx", ".js", ".java", ".rs"} <= registry.extensions


def test_import_reference_is_frozen() -> None:
    ref = ImportReference(language="python", file="a.py", line=1, raw="import a", target="a", kind="import")
    with pytest.raises(AttributeError):
        ref.target = "b"  # type: ignore[misc]
