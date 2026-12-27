# Source annotations

Annotations are comments only: no SDK, no runtime dependency, nothing executed.
They are extracted by language-aware adapters that tokenize strings, raw
strings, template literals and comments correctly, so markers inside string
literals or docstrings are ignored.

| Annotation | Scope | Purpose |
| --- | --- | --- |
| `@architecture-rule <RULE-ID>` | Test declaration | Maps a policy rule to one test whose report proves it. |
| `@architecture-module <module-id>` | File | Explicitly identifies the file as belonging to a module. |
| `@architecture-layer <layer-id>` | File | Explicitly identifies the file as belonging to a layer. |

## File-level identification annotations

Syntax:

```text
@architecture-module <module-id>
@architecture-layer <layer-id>
```

- `<module-id>` must match `^[a-z][a-z0-9-]*$` and exist in `model/modules.yaml`;
  `<layer-id>` must match the same pattern and exist in `model/layers.yaml`.
- They apply to the whole file and may appear in any comment near the top (or
  anywhere in a comment). `@architecture-module` lines in commented docs count
  as annotations because they are comments; put them only where intended.
- Multiple annotations of the same dimension, a convention/annotation
  disagreement, an unknown ID or malformed syntax produces
  `IDENTIFICATION_CONFLICT` / `INVALID_ANNOTATION`; affected rules are
  `NOT_VERIFIABLE`.
- Exclusions (`identification.yaml` `exclude`, consumer scope `exclude`) and
  scope `include` filters apply before annotation extraction.

## `@architecture-rule` and association rule

Syntax in a comment line:

```text
@architecture-rule <RULE-ID>
```

- `<RULE-ID>` must match `^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$` (case-sensitive) and
  exist in `model/policies.yaml`.
- The first whitespace-delimited token after the marker is the ID. Trailing
  prose on the same comment line is ignored.
- Several markers may appear on one line or in a stack of comment lines.

### Exact association rule

A rule marker is associated with a recognized test declaration when it appears
in a **whole-line comment** in the block immediately above that test:

1. Let `H` be the first line of the test header (the earliest decorator,
   attribute or annotation line, or the declaration line if none) and `D` the
   declaration line.
2. Walk upward from `H - 1` across blank lines and whole-line comments; the
   walk stops at any line containing code. Whole-line comments between `H` and
   `D` (for example between Java annotations and the method name) are part of
   the block too.
3. Every `@architecture-rule` marker in that block attaches to that test.
4. Multiple **different** rules may attach to the same test; results are
   independent per rule.
5. A marker in an inline comment (`def test_x(): # @architecture-rule ...`), in
   a comment separated from the test by any code line, above a non-test
   declaration, or at file level with no following test is **not** attached and
   yields `NOT_A_TEST`.
6. The same rule attached twice to one test or attached to two tests yields
   `DUPLICATE_ANNOTATION`; the rule is `NOT_VERIFIABLE` (never `PASS`).
7. Blank lines between the annotation block and the test are allowed, as are
   decorators/attributes between the annotation block and the declaration.

Examples:

```python
# @architecture-module orders
# @architecture-layer application

# @architecture-rule EXAMPLE-ARCH-002
@slow
def test_orders_boundaries():
    assert True
```

```ts
// @architecture-rule EXAMPLE-ARCH-002
test("orders boundaries", () => { expect(true).toBe(true); });

// multiple different rules on one test are allowed
// @architecture-rule RULE-ALPHA-001
// @architecture-rule RULE-BETA-002
test("two rules", () => {});
```

```java
// @architecture-rule EXAMPLE-ARCH-002
@Test
void ordersBoundariesAreCovered() {
    assertTrue(true);
}
```

```rust
// @architecture-rule EXAMPLE-ARCH-002
#[test]
fn orders_boundaries_are_covered() {
    assert_eq!(1 + 1, 2);
}
```

### Recognized test declarations

| Language | Adapter | Recognized declarations | Test identity used for correlation |
| --- | --- | --- | --- |
| Python | `tokenize` + `ast` | Module-level and class-level `def test_*` and `async def test_*` | file + name (+ class suite) |
| JavaScript / TypeScript | JS/TS lexer | `test("...", ...)`, `it("...", ...)` with optional `.only`/`.skip`/`.todo`/`.concurrent`/`.failing` modifiers, inside zero or more nested `describe("...", () => { ... })` blocks, with static string/template title (no `${}`) | file + title + ancestor `describe` titles |
| Java | Java lexer | Methods annotated with `@Test` (simple or qualified, e.g. `@org.junit.jupiter.api.Test`) | classname (`package.Class`) + method name, optional file attribute |
| Rust | Rust lexer | `fn` with attribute `#[test]`, `#[tokio::test]`, or any attribute path ending in `::test`; inline `mod` nesting tracked | file + function name (+ module path compatibility) |

### Diagnostics and results

| Situation | Diagnostic | Rule result |
| --- | --- | --- |
| Malformed rule marker / bad ID syntax | `INVALID_ANNOTATION` (warning) | No mapping; required rule without valid annotation is `NOT_VERIFIABLE`, optional is `SKIPPED` |
| Unknown annotation kind (e.g. `@architecture-history`) | `INVALID_ANNOTATION` | none |
| Rule ID not in `policies.yaml` | `UNKNOWN_RULE` (warning) | No mapping |
| Marker not attached to a recognized test | `NOT_A_TEST` (warning) | Known rule becomes `NOT_VERIFIABLE` |
| Same rule on same test twice or on two tests | `DUPLICATE_ANNOTATION` (warning) | `NOT_VERIFIABLE` |
| Annotation matches more than one execution, or report has no unique match | `AMBIGUOUS_TEST` (warning) | `NOT_VERIFIABLE` |
| No annotation, `required: true` (default) | none | `NOT_VERIFIABLE` |
| No annotation, `required: false` | none | `SKIPPED` |
| Annotated test not present in reports | none | `NOT_VERIFIABLE` (`reason: test_not_found`) |
| No test reports provided | none | `NOT_VERIFIABLE` (`reason: no_test_reports`) |
| Annotated test skipped or errored | none | `NOT_VERIFIABLE` |
| Annotated test failed | none | `FAIL` with the rule's severity |
| Annotated test passed | none | `PASS` |

Presence of an annotation is never evidence of compliance. A skipped or errored
test is never `PASS`. A missing/unreadable/malformed report file supplied via
CLI/Action is an error-severity `PARSE_ERROR` diagnostic (exit code 2) and
rules requiring correlation become `NOT_VERIFIABLE`.

## Language adapter details and limitations

- **Python**: comments come from `tokenize` (docstrings are strings and
  ignored); tests come from `ast`. Only `test_*` functions at module or class
  level are recognized; nested functions and dynamically generated tests are
  not. Syntax errors in a file are reported by the source scan as `PARSE_ERROR`
  and the file contributes no annotations/tests.
- **JavaScript/TypeScript**: reuses the language-aware JS lexer (strings,
  template literals with nested expressions, regex literals, line/block
  comments). `test.each`, dynamically computed titles, helper functions that
  call `test`, loop-generated tests, and tests declared through imported
  wrappers are not recognized. An annotation above `describe(...)` is not
  attached to tests inside it; place it directly above `test(...)`/`it(...)`.
- **Java**: lexical scanner supporting comments, strings, chars and text
  blocks. Only methods with an annotation whose simple name is `Test` are
  recognized (supports JUnit 4/5). Package and enclosing class names are
  tracked. Generated tests, parameterized annotations other than `@Test`,
  unicode-escaped identifiers and constructor-based tests are not recognized.
- **Rust**: lexical scanner with nested block comments, raw strings, byte
  strings and char literals. Attributes whose path is `test` or ends with
  `::test` (for example `#[tokio::test(flavor = "...")]`) are recognized on
  `fn` items; `pub`/`async`/`unsafe`/`const`/`extern` modifiers are allowed.
  Macro-generated tests (`#[test_case]`, proc macros) and `#[cfg]` evaluation
  are not performed.
- Comments inside block comments are still part of a comment; avoid writing
  annotation-like text in prose comments.

## Producing test reports

Run tests from the repository root so paths in reports match scanned files.

| Framework | Command / output | Verifier framework value |
| --- | --- | --- |
| pytest | `pytest --junitxml=reports/pytest.xml` | `pytest` or `auto` (pytest JUnit has `file` attributes) |
| Jest | `npx jest --json --outputFile=reports/jest.json` (or JUnit reporter) | `jest` or `auto` (JSON) |
| Vitest | `npx vitest run --reporter=json --outputFile=reports/vitest.json` or `--reporter=junit --outputFile=reports/vitest.xml` | `vitest` or `auto` |
| Java JUnit | Maven Surefire / Gradle JUnit XML | `junit` or `auto` |
| Rust | `cargo-nextest` JUnit output or converted JUnit XML | `junit` or `auto` |

Use fresh reports from the same commit. Stale or missing reports produce
`NOT_VERIFIABLE`, not `PASS`. `test-reports` inputs accept newlines, commas and
globs; relative report entries are resolved against the workspace/target or
current directory.

## Exclusions and scope

Annotation scanning skips files matched by `identification.yaml` `exclude`,
consumer scope `exclude` globs, or not matching a non-empty scope `include`
list. Excluded test files contribute no rule annotations (so required rules
become `NOT_VERIFIABLE`).
