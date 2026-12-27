from __future__ import annotations

from pathlib import Path

from architecture_verifier.annotations.base import AnnotationFileScan, Comment, TestDeclaration
from architecture_verifier.annotations.extract import ParsedFileAnnotations, parse_file_annotations
from architecture_verifier.annotations.java import JavaAnnotationAdapter
from architecture_verifier.annotations.javascript import JavaScriptAnnotationAdapter
from architecture_verifier.annotations.python import PythonAnnotationAdapter
from architecture_verifier.annotations.registry import AnnotationAdapterRegistry
from architecture_verifier.annotations.rust import RustAnnotationAdapter
from architecture_verifier.annotations.source import FileAnnotationSource
from architecture_verifier.core.models import DiagnosticCode
from tests.helpers import write_files

KNOWN_RULES = frozenset({"EXAMPLE-ARCH-001", "EXAMPLE-ARCH-002", "EXAMPLE-ARCH-003", "EXAMPLE-ARCH-004"})


def parse(
    path: str,
    source: str,
    adapter: PythonAnnotationAdapter
    | JavaScriptAnnotationAdapter
    | JavaAnnotationAdapter
    | RustAnnotationAdapter,
    known: frozenset[str] = KNOWN_RULES,
) -> tuple[AnnotationFileScan, ParsedFileAnnotations]:
    scan = adapter.extract(source, path)
    parsed = parse_file_annotations(
        file=path,
        source_lines=source.splitlines(),
        comments=scan.comments,
        tests=scan.tests,
        known_rule_ids=known,
    )
    return scan, parsed


def codes(parsed: ParsedFileAnnotations) -> list[str]:
    return [str(diagnostic.code) for diagnostic in parsed.diagnostics]


def test_python_adapter_extracts_comments_tests_and_ignores_strings() -> None:
    source = '''"""Module docstring with # @architecture-rule EXAMPLE-ARCH-001 and @architecture-module orders."""
# @architecture-module orders
# @architecture-layer application

VALUE = "# @architecture-rule EXAMPLE-ARCH-002"

# @architecture-rule EXAMPLE-ARCH-002
@slow
@mark(
    "x",
)
async def test_orders_boundaries():
    """# @architecture-rule EXAMPLE-ARCH-003 inside docstring"""
    assert True


class TestOrders:
    # @architecture-rule EXAMPLE-ARCH-003
    def test_method(self):
        def test_nested_not_collected():
            pass
        return "# @architecture-rule EXAMPLE-ARCH-004"
'''
    scan, parsed = parse("tests/test_orders.py", source, PythonAnnotationAdapter())
    assert [test.identity for test in scan.tests] == [
        "tests/test_orders.py::test_orders_boundaries",
        "tests/test_orders.py::TestOrders.test_method",
    ]
    assert scan.tests[0].line == 12
    assert scan.tests[0].header_line == 8
    assert scan.tests[1].suite == ("TestOrders",)
    assert scan.tests[1].class_name == "TestOrders"
    assert scan.tests[1].framework == "pytest"
    associations = {(item.rule_id, item.test.identity) for item in parsed.associations}
    assert associations == {
        ("EXAMPLE-ARCH-002", "tests/test_orders.py::test_orders_boundaries"),
        ("EXAMPLE-ARCH-003", "tests/test_orders.py::TestOrders.test_method"),
    }
    assert parsed.diagnostics == []
    assert [value.value for value in parsed.source_annotations.modules] == ["orders"]
    assert [value.value for value in parsed.source_annotations.layers] == ["application"]


def test_python_adapter_distinguishes_module_level_test_from_class_test() -> None:
    source = '''class TestA:
    # @architecture-rule EXAMPLE-ARCH-002
    def test_one(self):
        pass

# @architecture-rule EXAMPLE-ARCH-003
def helper():
    pass
'''
    scan, parsed = parse("tests/test_a.py", source, PythonAnnotationAdapter())
    assert len(scan.tests) == 1
    assert scan.tests[0].identity == "tests/test_a.py::TestA.test_one"
    assert [str(d.code) for d in parsed.diagnostics] == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 6
    assert [a.rule_id for a in parsed.associations] == ["EXAMPLE-ARCH-002"]


def test_javascript_adapter_describe_nesting_modifiers_and_literals() -> None:
    source = '''// @architecture-module orders
// @architecture-layer application
const fake = "// @architecture-rule EXAMPLE-ARCH-001";
const template = `// @architecture-rule EXAMPLE-ARCH-002 ${1}`;
const regex = /\\/\\/ @architecture-rule EXAMPLE-ARCH-003/;

describe("Orders", () => {
  describe("boundaries", () => {
    // @architecture-rule EXAMPLE-ARCH-002
    // @architecture-rule EXAMPLE-ARCH-003
    test("are covered", () => {
      expect(true).toBe(true);
    });
  });
  /* block annotation
   * @architecture-rule EXAMPLE-ARCH-004
   */
  it.only("top level", async () => {});
});
// @architecture-rule EXAMPLE-ARCH-001
it(`dynamic ${name} title`, () => {});
'''
    scan, parsed = parse("src/orders/orders.test.ts", source, JavaScriptAnnotationAdapter())
    assert [test.identity for test in scan.tests] == [
        "src/orders/orders.test.ts::Orders > boundaries > are covered",
        "src/orders/orders.test.ts::Orders > top level",
    ]
    assert scan.tests[0].suite == ("Orders", "boundaries")
    assert scan.tests[0].language == "typescript"
    assert scan.tests[0].framework == "jest-vitest"
    assert scan.tests[0].full_name == "Orders boundaries are covered"
    associations = {(item.rule_id, item.test.identity, item.line) for item in parsed.associations}
    assert associations == {
        ("EXAMPLE-ARCH-002", "src/orders/orders.test.ts::Orders > boundaries > are covered", 9),
        ("EXAMPLE-ARCH-003", "src/orders/orders.test.ts::Orders > boundaries > are covered", 10),
        ("EXAMPLE-ARCH-004", "src/orders/orders.test.ts::Orders > top level", 16),
    }
    # Dynamic template test title is not a recognized static test declaration.
    assert codes(parsed) == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 20
    assert [value.value for value in parsed.source_annotations.modules] == ["orders"]
    assert [value.value for value in parsed.source_annotations.layers] == ["application"]


def test_javascript_adapter_ignores_annotations_in_comments_of_non_tests() -> None:
    source = '''// @architecture-rule EXAMPLE-ARCH-001
function helper() {
  return "x";
}

const object = {
  // @architecture-rule EXAMPLE-ARCH-002
  test: () => {},
};
'''
    scan, parsed = parse("src/helper.js", source, JavaScriptAnnotationAdapter())
    assert scan.tests == ()
    assert {str(d.code) for d in parsed.diagnostics} == {"NOT_A_TEST"}


def test_java_adapter_junit_methods_and_identities() -> None:
    source = '''// @architecture-module orders
// @architecture-layer application
package com.example.orders;

import org.junit.jupiter.api.Test;

class OrdersBoundaryTest {
    // @architecture-rule EXAMPLE-ARCH-002
    @Test
    void ordersBoundariesAreCovered() {
        String fake = "// @architecture-rule EXAMPLE-ARCH-001";
        String block = """
            // @architecture-rule EXAMPLE-ARCH-003
            """;
    }

    // @architecture-rule EXAMPLE-ARCH-004
    void helperMethod() {
    }

    // @architecture-rule EXAMPLE-ARCH-001
    @org.junit.jupiter.api.Test
    @DisplayName("display name")
    public void fullyQualified() {
        assertTrue(true);
    }
}
'''
    scan, parsed = parse("src/test/java/com/example/orders/OrdersBoundaryTest.java", source, JavaAnnotationAdapter())
    assert [test.identity for test in scan.tests] == [
        "com.example.orders.OrdersBoundaryTest#ordersBoundariesAreCovered",
        "com.example.orders.OrdersBoundaryTest#fullyQualified",
    ]
    assert scan.tests[0].class_name == "com.example.orders.OrdersBoundaryTest"
    assert scan.tests[0].suite == ("OrdersBoundaryTest",)
    assert scan.tests[0].line == 10
    assert scan.tests[0].header_line == 9
    assert scan.tests[0].framework == "junit"
    associations = {(item.rule_id, item.test.name) for item in parsed.associations}
    assert associations == {
        ("EXAMPLE-ARCH-002", "ordersBoundariesAreCovered"),
        ("EXAMPLE-ARCH-001", "fullyQualified"),
    }
    assert [str(d.code) for d in parsed.diagnostics] == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 17


def test_rust_adapter_test_and_tokio_attributes_with_modules() -> None:
    source = '''// @architecture-module orders
// @architecture-layer application

// @architecture-rule EXAMPLE-ARCH-002
#[test]
fn orders_boundaries_are_covered() {
    let fake = "// @architecture-rule EXAMPLE-ARCH-001";
    let raw = r#"// @architecture-rule EXAMPLE-ARCH-003"#;
    /* nested /* plain */ comment */
}

// @architecture-rule EXAMPLE-ARCH-003
#[tokio::test(flavor = "multi_thread")]
async fn async_boundary_test() {}

// @architecture-rule EXAMPLE-ARCH-004
fn helper() {}

mod tests {
    // @architecture-rule EXAMPLE-ARCH-001
    #[test]
    fn nested_test() {}
}
'''
    scan, parsed = parse("tests/orders.rs", source, RustAnnotationAdapter())
    assert [test.identity for test in scan.tests] == [
        "tests/orders.rs::orders_boundaries_are_covered",
        "tests/orders.rs::async_boundary_test",
        "tests/orders.rs::tests::nested_test",
    ]
    assert scan.tests[0].header_line == 5
    assert scan.tests[0].line == 6
    assert scan.tests[2].suite == ("tests",)
    assert scan.tests[2].class_name == "tests"
    associations = {(item.rule_id, item.test.name) for item in parsed.associations}
    assert associations == {
        ("EXAMPLE-ARCH-002", "orders_boundaries_are_covered"),
        ("EXAMPLE-ARCH-003", "async_boundary_test"),
        ("EXAMPLE-ARCH-001", "nested_test"),
    }
    assert [str(d.code) for d in parsed.diagnostics] == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 16


def test_association_rule_blank_lines_allowed_but_code_stops_block() -> None:
    source = '''# @architecture-rule EXAMPLE-ARCH-002

# some explanatory comment

def test_first():
    pass

# @architecture-rule EXAMPLE-ARCH-003
VALUE = 1

def test_second():
    pass
'''
    scan, parsed = parse("tests/test_rule.py", source, PythonAnnotationAdapter())
    assert [test.name for test in scan.tests] == ["test_first", "test_second"]
    assert [(item.rule_id, item.test.name) for item in parsed.associations] == [
        ("EXAMPLE-ARCH-002", "test_first")
    ]
    assert [str(d.code) for d in parsed.diagnostics] == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 8


def test_inline_rule_comment_is_not_attached() -> None:
    source = '''def test_inline():  # @architecture-rule EXAMPLE-ARCH-002
    pass
'''
    scan, parsed = parse("tests/test_inline.py", source, PythonAnnotationAdapter())
    assert len(scan.tests) == 1
    assert parsed.associations == []
    assert [str(d.code) for d in parsed.diagnostics] == ["NOT_A_TEST"]
    assert parsed.diagnostics[0].resource.line == 1


def test_malformed_rule_annotations_produce_invalid_annotation() -> None:
    source = '''# @architecture-rule
# @architecture-rule example-arch-002
# @architecture-rule EXAMPLE_ARCH_002
# @architecture-history orders
# @architecture-rule EXAMPLE-ARCH-002
def test_ok():
    pass
'''
    _, parsed = parse("tests/test_invalid.py", source, PythonAnnotationAdapter())
    invalid = [d for d in parsed.diagnostics if d.code == DiagnosticCode.INVALID_ANNOTATION]
    assert len(invalid) == 4
    assert [d.resource.line for d in invalid] == [1, 2, 3, 4]
    assert [a.rule_id for a in parsed.associations] == ["EXAMPLE-ARCH-002"]


def test_unknown_rule_attached_produces_unknown_rule() -> None:
    source = '''# @architecture-rule DOES-NOT-EXIST-1
def test_unknown():
    pass
'''
    scan, parsed = parse("tests/test_unknown.py", source, PythonAnnotationAdapter())
    assert parsed.associations == []
    assert [str(d.code) for d in parsed.diagnostics] == ["UNKNOWN_RULE"]
    assert parsed.diagnostics[0].resource.line == 1


def test_unknown_rule_unattached_produces_both_diagnostics() -> None:
    source = '''# @architecture-rule DOES-NOT-EXIST-1
def helper():
    pass
'''
    _, parsed = parse("tests/test_unknown.py", source, PythonAnnotationAdapter())
    assert {str(d.code) for d in parsed.diagnostics} == {"UNKNOWN_RULE", "NOT_A_TEST"}


def test_blank_line_between_annotation_and_decorator_is_part_of_block() -> None:
    source = '''# @architecture-rule EXAMPLE-ARCH-002

@slow
def test_decorated():
    pass
'''
    scan, parsed = parse("tests/test_decorated.py", source, PythonAnnotationAdapter())
    assert scan.tests[0].header_line == 3
    assert [a.rule_id for a in parsed.associations] == ["EXAMPLE-ARCH-002"]


def test_malformed_identification_annotation_is_reported() -> None:
    source = '''# @architecture-module
# @architecture-layer BAD_LAYER
def test_x():
    pass
'''
    _, parsed = parse("tests/test_ident.py", source, PythonAnnotationAdapter())
    assert {str(d.code) for d in parsed.diagnostics} == {"INVALID_ANNOTATION"}
    assert [value.value for value in parsed.source_annotations.modules] == [""]
    assert [value.value for value in parsed.source_annotations.layers] == ["BAD_LAYER"]


def test_file_annotation_source_respects_exclude_and_include(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "tests/test_a.py": "# @architecture-rule EXAMPLE-ARCH-002\ndef test_a():\n    pass\n",
            "vendor/test_b.py": "# @architecture-rule EXAMPLE-ARCH-003\ndef test_b():\n    pass\n",
            "src/orders/service.py": "# @architecture-module orders\nx = 1\n",
        },
    )
    source = FileAnnotationSource(
        tmp_path,
        known_rule_ids=KNOWN_RULES,
        exclude_globs=("vendor/**",),
        include_globs=("tests/**", "src/**"),
    )
    scan = source.rule_scan()
    assert scan.scanned_files == ("src/orders/service.py", "tests/test_a.py")
    assert [assoc.rule_id for assoc in scan.associations_by_rule.get("EXAMPLE-ARCH-002", [])] == [
        "EXAMPLE-ARCH-002"
    ]
    assert "EXAMPLE-ARCH-003" not in scan.associations_by_rule
    assert [value.value for value in source.annotations_for("src/orders/service.py").modules] == ["orders"]
    assert source.annotations_for("vendor/ignored.py").modules == ()
    assert source.annotations_for("../outside.py").modules == ()


def test_file_annotation_source_detects_duplicates_same_test_and_across_tests(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "tests/test_dup.py": (
                "# @architecture-rule EXAMPLE-ARCH-002\n"
                "# @architecture-rule EXAMPLE-ARCH-002\n"
                "def test_same():\n"
                "    pass\n"
                "\n"
                "# @architecture-rule EXAMPLE-ARCH-003\n"
                "def test_one():\n"
                "    pass\n"
                "\n"
                "# @architecture-rule EXAMPLE-ARCH-003\n"
                "def test_two():\n"
                "    pass\n"
            )
        },
    )
    source = FileAnnotationSource(tmp_path, known_rule_ids=KNOWN_RULES)
    result = source.rule_scan()
    assert result.duplicate_rules == {"EXAMPLE-ARCH-002", "EXAMPLE-ARCH-003"}
    duplicates = [d for d in result.diagnostics if d.code == DiagnosticCode.DUPLICATE_ANNOTATION]
    assert len(duplicates) == 2
    by_rule = {d.evidence["rule_id"]: d for d in duplicates}
    assert len(by_rule["EXAMPLE-ARCH-002"].evidence["occurrences"]) == 2
    assert [item["test_name"] for item in by_rule["EXAMPLE-ARCH-003"].evidence["occurrences"]] == [
        "test_one",
        "test_two",
    ]


def test_annotation_adapter_registry_maps_extensions() -> None:
    registry = AnnotationAdapterRegistry()
    assert registry.adapter_for("a/b.py") is not None
    assert registry.adapter_for("a/b.tsx") is not None
    assert registry.adapter_for("a/B.java") is not None
    assert registry.adapter_for("a/b.rs") is not None
    assert registry.adapter_for("a/readme.md") is None


def test_direct_comment_and_test_dataclasses_are_frozen() -> None:
    comment = Comment("x", 1, 1)
    test = TestDeclaration(
        file="a.py",
        line=2,
        header_line=2,
        name="test_x",
        identity="a.py::test_x",
        language="python",
        framework="pytest",
    )
    assert comment.whole_line is True
    assert test.to_evidence()["framework_hint"] == "pytest"
