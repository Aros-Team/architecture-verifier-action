# Evidence, report and result format

## Report JSON

`report.json` follows `schemas/report.schema.json` (schema version `1.0`):

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-27T12:00:00.000000Z",
  "architecture": {
    "repository": "owner/repo",
    "ref": "v1.0.0",
    "spec_version": "1.0.0",
    "path": "/path/to/architecture"
  },
  "target": {"path": ".", "scope": "all"},
  "summary": {
    "overall": "fail",
    "counts": {"PASS": 0, "FAIL": 1, "WARNING": 0, "NOT_VERIFIABLE": 0, "SKIPPED": 0},
    "diagnostics": {"error": 0, "warning": 0}
  },
  "results": [
    {
      "rule_id": "EXAMPLE-ARCH-001",
      "title": "Orders must not depend on Notifications",
      "status": "FAIL",
      "severity": "error",
      "source": "module-dependencies",
      "resource": {"path": "src/orders/service.py", "line": 7},
      "evidence": {"violations": []},
      "message": "...",
      "recommendation": "..."
    }
  ],
  "diagnostics": [
    {
      "code": "PARSE_ERROR",
      "severity": "warning",
      "message": "...",
      "resource": {"path": "..."},
      "evidence": {}
    }
  ]
}
```

- Every result has `rule_id`, `title`, `status`, `severity`, `source`,
  `resource` (empty object when not applicable), `evidence`, `message`, and
  optional `recommendation`.
- `status` is one of `PASS`, `FAIL`, `WARNING`, `NOT_VERIFIABLE`, `SKIPPED`.
- `severity` comes from the policy (`error`, `warning`, `info`).
- `source` is the inspector name (`module-dependencies`, `layers`, `terraform`,
  `adr`, `test-annotation`) or the requested unavailable inspector/strategy.
- Diagnostics are separate from results. `overall` is `error` when any
  error-severity diagnostic exists, `fail` when an error-severity `FAIL` or
  required error-severity `NOT_VERIFIABLE` exists, `warning` for remaining
  non-pass findings, otherwise `pass`.

Multiple reports per rule are not used: one rule produces one `RuleResult`
unless an annotation maps a rule to multiple tests, which is diagnosed
(`DUPLICATE_ANNOTATION`) and yields one `NOT_VERIFIABLE` result.

## Diagnostics codes

Contract codes: `UNKNOWN_RULE`, `INVALID_ANNOTATION`, `NOT_A_TEST`,
`DUPLICATE_ANNOTATION`, `AMBIGUOUS_TEST`, `IDENTIFICATION_CONFLICT`,
`SCHEMA_VALIDATION_ERROR`, `UNSUPPORTED_SPEC_VERSION`,
`MODEL_VALIDATION_ERROR`, `PARSE_ERROR`, `NO_ARCHITECTURE_PATH`.

Verifier extensions: `CONFIGURATION_ERROR`, `ARCHITECTURE_SOURCE_ERROR`,
`INSPECTOR_UNAVAILABLE`, `INSPECTOR_ERROR`.

Annotation, identification and inspector parse diagnostics are warnings; they
make affected rules `NOT_VERIFIABLE` (or gate via the rule itself). Model
schema/semantic errors, missing architecture paths, config errors and
missing/unreadable test report paths are error diagnostics (exit code 2).
Terraform missing/unsafe paths and parse errors are warning `PARSE_ERROR`
diagnostics with `NOT_VERIFIABLE` results. ADR parse errors are warnings with
`NOT_VERIFIABLE`.

## Fail-on and exit codes

- `error` (default): gate fails on `FAIL` with severity `error` and on required
  `NOT_VERIFIABLE` with severity `error`.
- `warning`: also fails on `WARNING` results and `FAIL`/required
  `NOT_VERIFIABLE` with severity `warning`.
- `none`: only error diagnostics fail; rule findings do not fail the gate.
- Exit codes: `0` success, `1` gate failure, `2` configuration/schema/error
  diagnostic. Any error-severity diagnostic yields exit code 2 (and
  `overall: error`), even with `--fail-on none`.

## Evidence per inspector

### `module-dependencies`

```json
{
  "forbidden": [{"from": "orders", "to": "notifications"}],
  "scanned_files": 1,
  "imports_scanned": 1,
  "evaluated_files": {"orders": ["src/orders/service.py"]},
  "violations": [
    {
      "file": "src/orders/service.py",
      "line": 7,
      "import": "notifications.sender",
      "statement": "from notifications.sender import send",
      "language": "python",
      "source_module": "orders",
      "target_module": "notifications",
      "target_file": "src/notifications/sender.py"
    }
  ],
  "unverified": [{"reason": "conflicting_source_identification", "files": ["..."]}]
}
```

`unverified` is only present when checks could not complete. Reasons include
`conflicting_source_identification`, `unparseable_source_files`,
`no_source_files`, `conflicting_target_identification`. A violation found
elsewhere still yields `FAIL` with `unverified` recorded.

### `layers`

Same shape as `module-dependencies` with `from_layer`/`to_layer`,
`source_layer`/`target_layer`, `layer` dimension; violations include
`target_file` when the import resolved to a file.

### `terraform`

```json
{
  "forbidden_resource_types": ["example_forbidden_resource"],
  "terraform_paths": ["infrastructure/terraform"],
  "scanned_files": ["infrastructure/terraform/main.tf"],
  "resources_scanned": 2,
  "violations": [
    {
      "resource_type": "example_forbidden_resource",
      "resource_name": "bad",
      "address": "example_forbidden_resource.bad",
      "file": "infrastructure/terraform/main.tf",
      "line": 6
    }
  ],
  "unverified": [{"reason": "terraform_path_missing", "path": "infrastructure/terraform"}]
}
```

`terraform_paths` is omitted when no paths are declared (whole-target scan).
Reasons: `terraform_path_missing`, `unsafe_path`, `parse_error`,
`not_terraform_file`.

### `adr`

```json
{
  "decision": "ADR-0001",
  "file": "decisions/ADR-0001-example.md",
  "status": "Aceptado",
  "required_status": "Aceptado",
  "sections": ["Contexto", "Problema", "..."],
  "required_sections": ["Estado", "Contexto", "..."],
  "missing_sections": [],
  "violations": []
}
```

Failure reasons appear under `violations`:
`{"reason": "required_status_mismatch", "expected": "Aceptado", "actual": "Propuesto"}`
and/or `{"reason": "missing_sections", "sections": ["..."]}`. `adr_not_found`
uses `reason` plus `searched_directory`/`files_searched`.

### `test-annotation`

Normalized evidence for a correlated test:

```json
{
  "rule_id": "EXAMPLE-ARCH-002",
  "file": "tests/test_orders.py",
  "test": "test_orders_boundaries",
  "test_identity": "tests/test_orders.py::test_orders_boundaries",
  "language": "python",
  "framework_hint": "pytest",
  "annotation": {
    "file": "tests/test_orders.py",
    "line": 1,
    "rule_id": "EXAMPLE-ARCH-002"
  },
  "declaration": {
    "file": "tests/test_orders.py",
    "line": 2,
    "name": "test_orders_boundaries",
    "identity": "tests/test_orders.py::test_orders_boundaries",
    "language": "python",
    "framework_hint": "pytest",
    "suite": []
  },
  "framework": "pytest",
  "execution_status": "passed",
  "execution": {
    "framework": "pytest",
    "format": "junit",
    "name": "test_orders_boundaries",
    "status": "passed",
    "report": "reports/pytest.xml",
    "file": "tests/test_orders.py",
    "classname": "tests.test_orders",
    "full_name": "tests.test_orders.test_orders_boundaries"
  },
  "match": {
    "method": "python:file+name",
    "report": "reports/pytest.xml",
    "framework": "pytest",
    "name": "test_orders_boundaries",
    "status": "passed",
    "file": "tests/test_orders.py",
    "classname": "tests.test_orders"
  },
  "reports": ["reports/pytest.xml"]
}
```

`message` and `failure_message` are capped at ~500 characters. Errors before
correlation use `reason` and minimal context:

| Reason | Meaning |
| --- | --- |
| `no_annotation` | No valid annotated test found for a test-annotation rule (`required: true` -> `NOT_VERIFIABLE`, `required: false` -> `SKIPPED`). |
| `invalid_annotation_attachment` | Known rule annotated but not attached to a recognized test (`NOT_A_TEST`). |
| `duplicate_annotation` | Rule mapped more than once; evidence has `occurrences` (`file`, `line`, `test_identity`, `test_name`). |
| `test_report_error` | A supplied report path is missing/unreadable/malformed/invalid framework. |
| `no_test_reports` | Annotation found but no test report inputs were provided. |
| `test_not_found` | Zero executions matched; includes `reports`, `frameworks`, `executions_searched`. |
| `ambiguous_test` | More than one execution matched; evidence has `matched_executions` and `matches`; diagnostic `AMBIGUOUS_TEST`. |
| `test_skipped` / `test_error` | Matched execution status is skipped or error. |

Failing executions produce `FAIL` at the rule's severity (evidence includes
`execution_status: "failed"`).

## Test report normalization and correlation

Normalized execution fields: `framework` (`pytest`, `jest`, `vitest`,
`junit`), `name`, `status` (`passed`, `failed`, `skipped`, `error`),
`report_format` (`junit` or `json`), `file_path` (relative to target when
possible), `classname`, `suite` (Jest/Vitest `ancestorTitles`), `full_name`,
`report_path`, `message`, `line`.

- **pytest JUnit XML**: `<testcase name classname file line>`; child
  `<failure>` -> `failed`, `<error>` -> `error`, `<skipped>` -> `skipped`,
  otherwise `passed`.
- **Generic JUnit XML** (Java JUnit, Rust nextest, etc.): same elements;
  auto-detection labels XML `pytest` when testcases carry `file` attributes or
  a testsuite name mentions pytest, otherwise `junit` (a testsuite name with
  `vitest` labels it `vitest`). Explicit `--test-framework` overrides labels
  for XML; JSON is accepted for `jest`/`vitest` (and for `vitest` even if XML).
- **Jest / Vitest JSON**: `testResults[].name` is the file;
  `assertionResults[].title`, `fullName`, `ancestorTitles` and `status`
  (`passed` -> passed, `failed` -> failed, `pending`/`skipped`/`todo`/`disabled`
  -> skipped, anything else -> error). Auto detection uses `vitest` when the
  document has a `snapshot` key or the filename contains `vitest`, otherwise
  `jest`.
- File paths in reports are normalized to target-relative POSIX paths when
  absolute; an absolute path from a different checkout/job (for example
  `/home/runner/work/app/app/tests/x.ts`) is mapped only when that suffix
  exists as a real file under the target (never guessed). Unknown/outside files
  are kept as-is and therefore do not match source declarations.
- Multiple reports: each file/glob is parsed; identical resolved paths are
  deduplicated. Duplicate executions of the same annotated test across files
  are ambiguous by design.

Correlation is per language and never guessed:

| Language | Matching rule | Match methods |
| --- | --- | --- |
| Python | `name` (suffix `[...]` stripped) matches; file matches when present, otherwise derived from classname; suite/class must match when declared | `python:file+name[+class]`, `python:name+classname-derived-file` |
| Java | method `name` matches and classname equals `package.Class`; or file+name when classname absent | `junit:classname+name`, `junit:file+name` |
| JS / TS | JSON: normalized file + title/fullName + exact `ancestorTitles`; JUnit XML: file if present, otherwise suite/class identity | `jest-like:file+title+ancestorTitles`, `junit:file+title`, `junit:suite+title` |
| Rust | function name (last `::` segment) matches; file matches when present, otherwise classname must match/end with module path; `module::fn` prefix must match module | `junit:file+name`, `junit:classname-module+name` |

Zero matches -> `NOT_VERIFIABLE`; more than one -> `AMBIGUOUS_TEST` +
`NOT_VERIFIABLE` (for example parametrized pytest cases without distinct
identities, or the same test present in two reports).

## Markdown report

`report.md` has an overall header, metadata, status count table, results table
(rule, title, status, severity, source, message), detailed sections with
evidence JSON for non-passing results (FAIL/WARNING/NOT_VERIFIABLE) and a
diagnostics table.

## Consumer config

```yaml
scopes:
  backend:
    include: ["src/**"]
    exclude: ["**/generated/**"]
```

CLI: `--config PATH`; Action: `config-file`. Top-level unknown keys tolerated;
scope entries accept only `include`/`exclude` lists of non-empty strings.
