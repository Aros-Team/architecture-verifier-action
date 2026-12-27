# Architecture Verifier Action

Static verifier and GitHub Action that checks a consumer repository (code,
tests, Terraform, ADRs referenced by the architecture model) against an
architecture-as-code repository. It reads architecture data only, never runs
code from the architecture repository and never marks a rule `PASS` without a
real mechanism.

Supported in v1.0 (spec `>=1.0.0 <2.0.0`):

| Strategy | Inspector | What it verifies |
| --- | --- | --- |
| `static-analysis` | `module-dependencies` | Forbidden imports between model modules (Python, JS/TS, Java, Rust). |
| `static-analysis` | `layers` | Forbidden imports between model layers. |
| `static-analysis` | `terraform` | Forbidden Terraform resource types under `deployment.yaml` `terraform[].path`. |
| `adr` | `adr` | ADR exists, has required status and sections. |
| `test-annotation` | `test-annotation` | A test annotated with `@architecture-rule <RULE-ID>` ran and passed in a test report. |

`api-contracts` (`interfaces` / `io`) is planned and reported as
`NOT_VERIFIABLE` (or `SKIPPED` when `required: false`) with an
`INSPECTOR_UNAVAILABLE` diagnostic.

## Quick start (CLI)

```bash
python -m pip install -e ".[dev]"
architecture-verifier verify \
  --architecture ./architecture \
  --target . \
  --scope backend \
  --config .architecture-verifier.yaml \
  --test-report artifacts/tests.xml \
  --test-framework auto \
  --fail-on error \
  --report-format both \
  --report-dir architecture-report
```

Exit codes: `0` success, `1` gate failure according to `--fail-on`, `2`
configuration/schema/evidence diagnostic error. `validate --architecture PATH`
checks only the architecture repository.

A runnable demo is in [`examples/consumer-demo`](examples/consumer-demo):
`EXAMPLE-ARCH-001` fails on a real forbidden import, annotated test
`EXAMPLE-ARCH-002` passes from `reports/pytest.xml`, and Terraform/ADR rules
pass.

## Quick start (GitHub Action)

```yaml
name: Verify architecture
on: [pull_request, push]
permissions:
  contents: read
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Run tests
        run: pytest --junitxml=reports/pytest.xml
      - name: Verify architecture
        uses: Aros-Team/architecture-verifier-action@v0.2.0 # pin a tag or commit SHA
        with:
          architecture-repository: your-org/architecture-template
          architecture-ref: v0.2.0
          test-reports: reports/pytest.xml
          test-framework: auto
          fail-on: error
          report-format: both
          report-dir: architecture-report
```

If tests run in a different job, upload `reports/` with
`actions/upload-artifact` (`if: always()`) and download it before verification.
See [`docs/github-action.md`](docs/github-action.md).

### Inputs and outputs

| Input | Default | Description |
| --- | --- | --- |
| `architecture-repository` | required | `owner/repo` of the architecture repository (tarball download via GitHub API). |
| `architecture-ref` | `main` | Tag, branch or commit. |
| `token` | empty | Token to read a private architecture repository (defaults to `GITHUB_TOKEN`). |
| `scope` | `all` | Scope label mapped to include/exclude globs via `config-file`. |
| `config-file` | empty | Consumer config YAML (see below). |
| `test-reports` | empty | Newline/comma-separated paths or globs of test reports. |
| `test-report` | empty | Single report path alias added to `test-reports`. |
| `test-framework` | `auto` | `auto`, `pytest`, `jest`, `vitest` or `junit`. |
| `fail-on` | `error` | `error`, `warning` or `none`. |
| `report-format` | `both` | `both`, `json` or `markdown`. |
| `report-dir` | `architecture-report` | Output directory relative to the workspace. |

| Output | Description |
| --- | --- |
| `result` | `pass`, `fail` or `error` (from exit code 0/1/2). |
| `errors` | Error-severity `FAIL` results plus error-severity diagnostics. |
| `warnings` | Non-error `FAIL` results, `WARNING` results and warning diagnostics. |
| `report-path` | Workspace-relative path to the Markdown report, or JSON if Markdown was not requested. |
| `report-json` | Path to `report.json` (empty if not generated). |
| `report-markdown` | Path to `report.md` (empty if not generated). |

Consumer config file format:

```yaml
scopes:
  backend:
    include: ["src/**", "services/**"]   # optional; only matching files are scanned
    exclude: ["**/generated/**"]        # optional; extra excludes
```

The action also writes a job summary (`GITHUB_STEP_SUMMARY`) and GitHub
annotations (`::error`, `::warning`, `::notice`).

## Flow diagrams

### Overall verification flow

```mermaid
flowchart LR
  subgraph Consumer["Consumer repository"]
    CODE["Source code"]
    TESTS["Tests + annotation comments"]
    REPORTS["Test report artifacts<br/>pytest XML / JUnit / Jest / Vitest JSON"]
    TF["Terraform files"]
  end
  subgraph Arch["Architecture repository (data only)"]
    MANIFEST["architecture.yaml + schemas"]
    MODEL["model/*.yaml<br/>modules, layers, deployment, policies, identification"]
    ADR["decisions/*.md"]
    ARCH_TF["Terraform paths in deployment.yaml"]
  end
  ACTION["Action or CLI"] --> FETCH["Download tarball or read local path"]
  FETCH --> MANIFEST --> VALIDATE["Validate spec_version, JSON Schemas, semantics"]
  VALIDATE --> ENGINE["VerificationEngine"]
  MODEL --> ENGINE
  CODE --> ENGINE
  TESTS --> ENGINE
  REPORTS --> ENGINE
  TF --> ENGINE
  ADR --> ENGINE
  ARCH_TF --> ENGINE
  ENGINE --> RESULTS["Rule results + diagnostics"]
  RESULTS --> REPORTS_OUT["report.json / report.md"]
  RESULTS --> ANNOT["GitHub annotations + outputs"]
  RESULTS --> EXIT["Exit code 0/1/2"]
```

### Identification: conventions and file annotations

```mermaid
flowchart LR
  FILE["Target source file"] --> EXCL{"Excluded?<br/>identification.yaml exclude<br/>config scope exclude"}
  EXCL -- yes --> SKIP["Ignored"]
  EXCL -- no --> LEX["Language-aware comment lexer<br/>Python / JS-TS / Java / Rust"]
  LEX --> ANN["@architecture-module id<br/>@architecture-layer id"]
  FILE --> CONV["identification.yaml<br/>paths globs + import_prefixes"]
  ANN --> RESOLVER["IdentificationResolver"]
  CONV --> RESOLVER
  RESOLVER -->|match| ID["module_id / layer_id"]
  RESOLVER -->|disagree, duplicate,<br/>unknown ID, malformed| CONFLICT["INVALID_ANNOTATION /<br/>IDENTIFICATION_CONFLICT<br/>rule NOT_VERIFIABLE"]
  ID --> INSPECT["module-dependencies / layers"]
```

### Imports and language adapters

```mermaid
flowchart LR
  SRC["Target files"] --> REG["ImportAdapterRegistry<br/>by extension"]
  REG --> PY["Python<br/>ast"]
  REG --> JS["JS / TS<br/>comment/string-aware lexer"]
  REG --> JV["Java<br/>comment/string-aware lexer"]
  REG --> RS["Rust<br/>comment/string-aware lexer"]
  PY --> REF["ImportReference<br/>file, line, target, relative"]
  JS --> REF
  JV --> REF
  RS --> REF
  REF --> RES["IdentificationResolver<br/>relative file or import_prefixes"]
  RES --> GRAPH["Forbidden pairs from policy params"]
  GRAPH --> OUT["FAIL + violation evidence<br/>PASS when all clean<br/>NOT_VERIFIABLE on no files,<br/>conflict or parse error"]
```

### Test annotations and correlation

```mermaid
flowchart LR
  TEST["Test source comments"] --> ADAPT["Language-aware adapters<br/>pytest def test_*, Jest/Vitest test()/it(),<br/>JUnit @Test, Rust #[test] variants"]
  ADAPT --> ASSOC["Association rule:<br/>whole-line comment block<br/>directly above a test header"]
  ASSOC --> VALID{"Rule ID syntax +<br/>exists in policies?"}
  VALID -->|bad syntax| INV["INVALID_ANNOTATION"]
  VALID -->|not above a test| NAT["NOT_A_TEST"]
  VALID -->|unknown ID| UNK["UNKNOWN_RULE"]
  VALID -->|duplicate mapping| DUP["DUPLICATE_ANNOTATION<br/>NOT_VERIFIABLE"]
  VALID -->|one test| CORR["Correlate: file +<br/>test identity + suite/class"]
  REP["Test reports<br/>pytest XML, JUnit XML,<br/>Jest/Vitest JSON"] --> PARSE["Parsers -> TestExecution<br/>framework, file, classname,<br/>suite, normalized status"]
  PARSE --> CORR
  CORR -->|0 matches| NF["NOT_VERIFIABLE<br/>test not executed"]
  CORR -->|more than 1| AMB["AMBIGUOUS_TEST<br/>NOT_VERIFIABLE"]
  CORR -->|unique passed| PASS["PASS"]
  CORR -->|unique failed| FAIL["FAIL (rule severity)"]
  CORR -->|skipped or error| SKIP["NOT_VERIFIABLE"]
```

### Terraform verification

```mermaid
flowchart LR
  DEP["deployment.yaml<br/>terraform[].path"] --> PATHS{"Paths declared?"}
  PATHS -- yes --> CHECK["Resolve inside target safely<br/>missing path -> PARSE_ERROR"]
  PATHS -- no --> WHOLE["Walk whole target"]
  CHECK --> FILES[".tf + .tf.json files<br/>minus excluded paths"]
  WHOLE --> FILES
  FILES --> HCL["python-hcl2 parse tree<br/>(JSON parser for .tf.json)"]
  HCL -->|syntax error| PER["PARSE_ERROR + NOT_VERIFIABLE"]
  HCL --> BLOCKS["resource TYPE NAME blocks<br/>with file + line"]
  BLOCKS --> MATCH{"TYPE in<br/>forbidden_resource_types?"}
  MATCH -- yes --> TFAIL["FAIL with resource evidence"]
  MATCH -- no --> TPASS["PASS"]
```

### ADR verification

```mermaid
flowchart LR
  POL["policy strategy: adr<br/>params.decision, required_status,<br/>required_sections"] --> DIR["Architecture repo<br/>decisions.directory"]
  DIR --> SCAN["Walk Markdown files"]
  SCAN --> HEAD["Find '# ADR-0001: title'<br/>outside code fences"]
  HEAD -->|missing| AFR["FAIL adr_not_found"]
  HEAD -->|0 matches, filename matches ID| PARSE["PARSE_ERROR + NOT_VERIFIABLE"]
  HEAD -->|more than 1| AMB["PARSE_ERROR + NOT_VERIFIABLE"]
  HEAD -->|1 file| META["Parse - **Estado:** value<br/>and ## sections"]
  META --> CHK{"status matches?<br/>sections present?<br/>(Estado satisfied by status line)"}
  CHK -- yes --> APASS["PASS"]
  CHK -- no --> AFAIL["FAIL with missing_sections /<br/>required_status_mismatch evidence"]
```

### Reports, annotations and gate

```mermaid
flowchart LR
  R["Rule results + diagnostics"] --> JSON["report.json<br/>(schema 1.0)"]
  R --> MD["report.md"]
  R --> GHA["GitHub workflow commands<br/>FAIL -> error/warning/notice<br/>required NOT_VERIFIABLE -> warning<br/>diagnostics error/warning"]
  R --> SUMMARY["GITHUB_STEP_SUMMARY"]
  R --> OUTPUTS["GITHUB_OUTPUT<br/>result, errors, warnings,<br/>report paths"]
  R --> GATE{"fail-on gate"}
  GATE -->|schema/config/evidence error diag| E2["exit 2"]
  GATE -->|gate failure| E1["exit 1"]
  GATE -->|ok| E0["exit 0"]
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md): adapter architecture, engine pipeline, extension points, security model.
- [`docs/annotations.md`](docs/annotations.md): exact annotation syntax, association rule, language test recognition, diagnostics, limitations.
- [`docs/evidence-format.md`](docs/evidence-format.md): result/report format, evidence per inspector, normalized test execution format, correlation rules, diagnostics, exit codes.
- [`docs/terraform.md`](docs/terraform.md): Terraform inspector behavior and limitations.
- [`docs/adr.md`](docs/adr.md): ADR conventions, parameters, failure modes.
- [`docs/github-action.md`](docs/github-action.md): action inputs/outputs, permissions, artifacts across jobs, Docker image, local entrypoint testing.
- [`docs/releases.md`](docs/releases.md): Release Please, versioning, tags and pinning.

Repository contents:

```text
src/architecture_verifier/   Python package (CLI, engine, adapters, inspectors, reporters, action entrypoint)
schemas/report.schema.json   JSON Schema for report.json
action.yml, Dockerfile       GitHub Docker Action
examples/consumer-demo/      Runnable consumer demo with real FAIL and PASS
tests/                       Pytest suite (unit, integration, action entrypoint, demo)
docs/                        Detailed documentation
```
