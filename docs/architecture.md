# Verifier architecture

The verifier is a small Python package (`src/architecture_verifier/`) that reads
an architecture repository as data, validates it, and applies its policy rules
to a consumer target. The CLI and the GitHub Action call the same
`VerificationEngine` through `cli.execute_verify`.

## Package layout

```text
architecture_verifier/
  cli.py                     argparse CLI, execute_verify shared with the Action
  action_entrypoint.py       reads INPUT_*, writes GITHUB_OUTPUT/STEP_SUMMARY/annotations
  git_source.py              local path or safe GitHub tarball download/extract
  parser/architecture_loader.py  spec_version check, JSON Schema + semantic validation
  model/architecture.py      typed model (modules, layers, policies, deployment, decisions)
  core/models.py             Status, Diagnostic, RuleResult, VerificationReport, fail-on gate
  core/config.py             consumer config: scopes.<label>.include/exclude
  core/engine.py             runs every policy through the inspector registry
  identification/            globs, conventions, resolver, AnnotationSource protocol
  annotations/               language-aware comment/test adapters and target scan
  test_reports/              report parsers, loader (globs), correlation
  inspectors/                imports/ adapters + module/layer/terraform/adr/test-annotation
  reporters/                 JSON, Markdown, GitHub workflow-command annotations
  rules/registry.py          (strategy, inspector) -> inspector instance registry
```

## Engine pipeline

1. `open_architecture_source` reads a local directory or downloads
   `https://api.github.com/repos/{owner}/{repo}/tarball/{ref}` and extracts it
   with member, size, link and traversal checks.
2. `load_architecture`:
   - reads `spec_version` and rejects anything outside `>=1.0.0 <2.0.0` with
     `UNSUPPORTED_SPEC_VERSION` before touching model files;
   - validates the manifest and each model file against the JSON Schemas
     shipped by the architecture repository and resolves paths inside the
     architecture root;
   - runs semantic validation (duplicate IDs, unknown references, safe relative
     paths).
3. `load_config` reads optional consumer scope filters.
4. `VerificationEngine.verify` builds an `IdentificationResolver` and an
   `InspectorContext`:
   - By default the context gets a `FileAnnotationSource` that lazily extracts
     file-level identification annotations from the target and scans all
     supported files once for test annotations.
   - Test reports and framework are attached to the context and loaded once.
5. Every policy is resolved through `InspectorRegistry` by
   `(verification.strategy, verification.inspector or default)`:
   - `static-analysis` -> `module-dependencies`, `layers`, `terraform`
   - `adr` -> `adr`
   - `test-annotation` -> `test-annotation`
   - `api-contracts` / `interfaces` / `io` and unknown pairs are not
     registered: the engine returns `NOT_VERIFIABLE` (`SKIPPED` when
     `required: false`) and an `INSPECTOR_UNAVAILABLE` warning diagnostic.
6. Each inspector returns an `InspectorOutcome` (status, message, resource,
   evidence, recommendation, diagnostics). Unexpected inspector exceptions are
   converted to `NOT_VERIFIABLE` + `INSPECTOR_ERROR`, never `PASS`.
7. Diagnostics are deduplicated and kept separate from rule results.
8. Reports are written as `report.json` / `report.md`; exit code comes from
   `compute_exit_code`.

## Adapter architecture

Three extension points are deliberately small and typed:

- **Import adapters** (`inspectors/imports/base.py: ImportAdapter`): extract
  `ImportReference` values from source. Default: Python `ast`, JS/TS lexer,
  Java lexer, Rust lexer. A custom `ImportAdapterRegistry` can be passed to
  `VerificationEngine(import_registry=...)`.
- **Annotation adapters** (`annotations/base.py: AnnotationAdapter`): extract
  comments and test declarations language-aware. Marker parsing, association
  and diagnostics are language independent in `annotations/extract.py`.
- **Inspectors** (`inspectors/base.py: Inspector`): implement `inspect(policy,
  context) -> InspectorOutcome`. Register new ones with
  `InspectorRegistry.register(strategy, inspector)` and pass
  `registry=...` to the engine.

`AnnotationSource` (Phase 1 interface) supplies file-level module/layer
annotations to the resolver. `FileAnnotationSource` implements it from real
source files and adds rule annotation scanning; tests inject
`StaticAnnotationSource` for file-level annotations.

## Identification

`IdentificationResolver` combines:

- `identification.yaml` conventions (`modules.<id>.paths` / `import_prefixes`,
  `layers.<id>.paths` / `import_prefixes`, `exclude`), and
- file-level comments `@architecture-module <id>` / `@architecture-layer <id>`.

Every candidate ID is collected; disagreement (convention vs annotation, two
annotations, overlapping conventions, unknown/malformed ID, ambiguous import
prefix, ambiguous target file) records `IDENTIFICATION_CONFLICT` or
`INVALID_ANNOTATION` and marks the dimension conflicting so dependent rules
return `NOT_VERIFIABLE`. Exclusions combine `identification.yaml` `exclude`
globs, consumer scope `exclude` globs and scope `include` filters.

## Scope and config

```yaml
scopes:
  backend:
    include: ["src/**", "services/**"]
    exclude: ["**/generated/**"]
```

Unmapped scope labels scan the whole target and are recorded in
`target.scope`. Scope filters apply to source scanning, annotation scanning and
Terraform scanning (Terraform respects excludes, not includes, because
infrastructure usually lives outside source directories; declared paths are
still resolved inside the target). Unknown top-level config keys are tolerated;
unknown keys inside a scope entry are rejected with `CONFIGURATION_ERROR`.

## Security model

- Architecture repository content is never executed: YAML, JSON Schema,
  Markdown ADR and schema files are parsed as data.
- Remote architecture repositories are downloaded as GitHub tarballs over
  HTTPS with `urllib`; optional bearer token; download size, member count,
  extracted size, absolute paths, traversal, links and special files are
  rejected before extraction.
- Model paths, Terraform paths and ADR paths are resolved inside their
  respective roots; symlinks are skipped when walking target trees.
- HCL is parsed with `python-hcl2`; no Terraform command, provider or function
  is evaluated.
- The verifier never runs tests. Test reports are evidence supplied by the
  consumer CI; protect CI so untrusted workflows cannot forge reports.
- Annotations are comments only; lexers ignore string literals and
  docstrings. Malformed annotations are diagnosed, not silently ignored.

## Known limitations

- Not a full parser for JS/TS, Java or Rust: declarations generated by macros,
  helpers, dynamic test titles or unusual syntax may not be recognized.
- `api-contracts` and cloud/deployment checks beyond Terraform are planned.
- Test reports are matched per rule to exactly one execution; parametrized
  tests producing several executions are reported as `AMBIGUOUS_TEST`.
- Terraform modules referenced through `module` blocks are not followed.
- See the language-specific documents for details.
