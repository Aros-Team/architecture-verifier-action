# Terraform inspector

Policy:

```yaml
- id: EXAMPLE-ARCH-004
  title: Infrastructure must not provision forbidden resource types
  severity: error
  verification:
    strategy: static-analysis
    inspector: terraform
    params:
      forbidden_resource_types:
        - example_forbidden_resource
```

## What is scanned

1. If `model/deployment.yaml` declares `terraform[].path` entries, every path
   is resolved **inside the consumer target** (must be relative; absolute
   paths, `~` and `..` escapes are rejected as `unsafe_path`).
   - A missing path produces a `PARSE_ERROR` warning diagnostic and
     `NOT_VERIFIABLE` (`reason: terraform_path_missing`): the verifier will not
     pretend the infrastructure is clean when the declared directory is absent.
   - A file path may point directly to a `.tf` / `.tf.json` file.
   - A directory is walked recursively without following symlinks.
2. If no Terraform paths are declared, the whole target is walked.

Files matched by `identification.yaml` `exclude` or consumer scope `exclude`
are skipped. Scope `include` filters do not restrict Terraform scanning
(infrastructure usually sits outside source directories).

## Parsing and detection

- `.tf` files are parsed with `python-hcl2` (`hcl2.parses`). Resource blocks
  are read from the parse tree: block type `resource`, two labels (`TYPE`,
  `NAME`), and the block's start line from parser metadata. Comments and
  string literals are never mistaken for resource blocks.
  - Note: HCL2 treats the built-in `terraform_data "name"` block as managed
    resource type `terraform_data`; it is reported as such if listed in
    `forbidden_resource_types`.
- `.tf.json` files are parsed with Python's JSON parser. Both Terraform JSON
  shapes (`{"resource": {"TYPE": {"NAME": {...}}}}` and list form) are
  supported; line is reported as 1 because JSON has no parser line mapping
  here.
- Other files (`.tfvars`, `.hcl`, Terragrunt, generated templates) are not
  scanned.

## Results

| Situation | Result | Evidence / diagnostics |
| --- | --- | --- |
| Forbidden `TYPE` resource found | `FAIL` | `resource.resource_type/name/address/file/line`, `violations`, `scanned_files`, `resources_scanned`; resource points to the first violation |
| Parsed all files, none forbidden | `PASS` | `violations: []`, counts |
| Parse/read error, path missing or unsafe, no violation found | `NOT_VERIFIABLE` | `unverified` reasons (`parse_error`, `terraform_path_missing`, `unsafe_path`, `not_terraform_file`), warning `PARSE_ERROR` diagnostics |
| Violation found and another file/path had a problem | `FAIL` | violations plus `unverified` and diagnostics |
| `forbidden_resource_types` missing/empty/not list of strings | `NOT_VERIFIABLE` | error diagnostic `MODEL_VALIDATION_ERROR` (exit 2) |

Scanned paths, resources and violations are sorted deterministically.

## Limitations

- `module` blocks are not followed; only files under the scanned target paths
  are inspected (files from remote/local Terraform modules are not fetched).
- HCL expressions/functions are parsed as data and never evaluated; dynamic
  resource types are not resolved.
- `.tf.json` line numbers are always 1.
- Symlinks are skipped; excluded paths are not parsed.
- The inspector checks resource types only (not attributes or nested blocks).
