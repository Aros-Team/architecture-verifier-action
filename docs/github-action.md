# GitHub Action

The repository ships a Docker action (`action.yml`, `Dockerfile`). The
entrypoint builds the same arguments as the CLI and calls
`architecture_verifier.cli.execute_verify`, so local CLI and Action behavior
are identical.

## Inputs

| Input | Required | Default | Notes |
| --- | --- | --- | --- |
| `architecture-repository` | yes | - | `owner/repo` validated before URL construction. |
| `architecture-ref` | no | `main` | Branch, tag or commit. |
| `token` | no | `""` | Token for private architecture repo; falls back to `GITHUB_TOKEN`/`GH_TOKEN`. |
| `scope` | no | `all` | Scope label mapped through `config-file`. |
| `config-file` | no | `""` | Consumer YAML config (relative to workspace). |
| `test-reports` | no | `""` | Newline/comma-separated paths or globs. |
| `test-report` | no | `""` | Single path alias appended to `test-reports`. |
| `test-framework` | no | `auto` | `auto`, `pytest`, `jest`, `vitest`, `junit`. |
| `fail-on` | no | `error` | `error`, `warning`, `none`. |
| `report-format` | no | `both` | `both`, `json`, `markdown`. |
| `report-dir` | no | `architecture-report` | Relative to `GITHUB_WORKSPACE`. |

Inputs are read from `INPUT_*` environment variables: hyphens become
underscores (`INPUT_CONFIG_FILE`) with fallback to the hyphenated name
(`INPUT_CONFIG-FILE`).

## Outputs

| Output | Meaning |
| --- | --- |
| `result` | `pass` (exit 0), `fail` (exit 1), `error` (exit 2). |
| `errors` | `FAIL` results with severity `error` + error-severity diagnostics. |
| `warnings` | `FAIL` results with non-error severity + `WARNING` results + warning-severity diagnostics. |
| `report-path` | Workspace-relative Markdown report path, or JSON path if Markdown was not requested. |
| `report-json` | Workspace-relative `report.json` path (empty if not generated). |
| `report-markdown` | Workspace-relative `report.md` path (empty if not generated). |

Outputs are written to `GITHUB_OUTPUT`; subsequent steps can read them with
`${{ steps.verify.outputs.result }}` etc. Paths are relative so they work on
the host runner in later steps.

## Annotations and summary

The Action prints GitHub workflow commands to stdout:

- `FAIL` with severity `error` -> `::error`; `warning` -> `::warning`;
  `info` -> `::notice`.
- `WARNING` status -> `::warning`.
- Required `NOT_VERIFIABLE` -> `::warning` (never `::error`); optional
  `NOT_VERIFIABLE`, `PASS`, `SKIPPED` are not annotated.
- Error diagnostics -> `::error`; warning diagnostics -> `::warning`.

File paths are relative to the workspace when possible; annotations without a
file omit the `file`/`line` properties. `%`, `\r`, `\n` are escaped as
`%25`, `%0D`, `%0A`, and property values also escape `:` and `,` as `%3A`,
`%2C`. The Markdown report (or generated equivalent when only JSON was
requested) is appended to `GITHUB_STEP_SUMMARY`.

## Workflows

Minimal single-job workflow:

```yaml
name: Architecture verification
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
        uses: Aros-Team/architecture-verifier-action@v0.1.0 # pin tag/SHA
        with:
          architecture-repository: your-org/architecture-template
          architecture-ref: v0.1.0
          test-reports: reports/pytest.xml
          fail-on: error
          report-dir: architecture-report
```

Tests and verification in separate jobs with artifacts:

```yaml
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pip install -r requirements.txt pytest && pytest --junitxml=reports/pytest.xml
      - name: Upload test reports
        if: always()   # keep reports even when tests fail so the rule is FAIL, not missing
        uses: actions/upload-artifact@v4
        with:
          name: test-reports
          path: reports/
          if-no-files-found: error
  verify:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/download-artifact@v4
        with:
          name: test-reports
          path: reports/
      - uses: Aros-Team/architecture-verifier-action@v0.1.0
        with:
          architecture-repository: your-org/architecture-template
          architecture-ref: v0.1.0
          test-reports: reports/**
          report-dir: architecture-report
```

Only `contents: read` is needed by the verify job. Private architecture
repositories need a readable token passed as `token` (for example a GitHub App
token or fine-grained PAT stored as `secrets.ARCHITECTURE_TOKEN`, or
`${{ secrets.GITHUB_TOKEN }}` when it has access). If `token` is omitted, the
entrypoint falls back to the `GITHUB_TOKEN`/`GH_TOKEN` environment variables
when the workflow sets them; otherwise the request is unauthenticated, which
works for public architecture repositories (rate limits may apply), or use a
GitHub App/PAT for higher limits. For GitHub Enterprise, `GITHUB_API_URL` is
honored; `ARCHITECTURE_VERIFIER_API_BASE_URL` overrides the API base for local
testing.

## Docker image

- Base image `python:3.12-slim`; installs the package with pip.
- Runs as non-root user `1001:1001` (`verifier`). On GitHub-hosted runners the
  mounted workspace is writable by the runner UID; self-hosted runners must
  allow UID 1001 to read the workspace and write `report-dir`/`GITHUB_OUTPUT`.
- No `git` binary is required: the architecture repository is fetched as a
  tarball via HTTPS and extracted safely.
- Entry point: `architecture-verifier-action`
  (`architecture_verifier.action_entrypoint:main`).

Local entrypoint test without GitHub (uses a local HTTP server in tests):

```bash
GITHUB_WORKSPACE=$PWD \
GITHUB_OUTPUT=/tmp/out.txt GITHUB_STEP_SUMMARY=/tmp/summary.md \
ARCHITECTURE_VERIFIER_API_BASE_URL=http://127.0.0.1:8000 \
INPUT_ARCHITECTURE_REPOSITORY=owner/repo INPUT_ARCHITECTURE_REF=v1.0.0 \
INPUT_TEST_REPORTS=reports/pytest.xml \
python -m architecture_verifier.action_entrypoint
```

The architecture repository URL is validated `owner/repo`; local paths are
rejected by the Action input (use the CLI `--architecture` for local paths).
The local HTTP server must serve `GET /repos/owner/repo/tarball/<ref>` with a
tarball.

## Consumer config file

```yaml
scopes:
  backend:
    include: ["src/**", "services/**"]
    exclude: ["**/generated/**"]
```

Pass it with `config-file: .architecture-verifier.yaml` and select a scope
with `scope: backend`. Unmapped scopes scan everything.
