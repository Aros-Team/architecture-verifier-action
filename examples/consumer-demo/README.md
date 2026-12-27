# Consumer demo

Small runnable consumer used to demonstrate the verifier and GitHub Action on a
real violation and passing checks. It uses a local copy of the example
architecture (`architecture/`, spec `1.0.0`, rules `EXAMPLE-ARCH-001` to
`EXAMPLE-ARCH-005`).

## What the demo shows

| Rule | Source of evidence | Expected result |
| --- | --- | --- |
| `EXAMPLE-ARCH-001` | `src/orders/service.py` imports `notifications` | **FAIL** |
| `EXAMPLE-ARCH-002` | `tests/test_orders_boundaries.py` annotated test passed in `reports/pytest.xml` | **PASS** |
| `EXAMPLE-ARCH-003` | `src/catalog/service.py` (domain) has no forbidden layer imports | **PASS** |
| `EXAMPLE-ARCH-004` | `infrastructure/terraform/main.tf` has no forbidden resource type | **PASS** |
| `EXAMPLE-ARCH-005` | `architecture/decisions/ADR-0001-example.md` accepted | **PASS** |

The run exits with code `1` because of the real `EXAMPLE-ARCH-001` violation.

## Run locally with the CLI

From the repository root, after installing the package (`pip install -e ".[dev]"`):

```bash
cd examples/consumer-demo
../../.venv/bin/architecture-verifier verify \
  --architecture architecture \
  --target . \
  --test-report reports/pytest.xml \
  --test-framework auto \
  --report-dir architecture-report
```

Open `architecture-report/report.md` and `architecture-report/report.json`.
The command prints a summary, writes both reports, and exits `1` because of
`EXAMPLE-ARCH-001` (`FAIL`). `EXAMPLE-002` is `PASS` only because
`reports/pytest.xml` contains a matching passed test execution; the annotation
alone would not be enough.

## Use it from GitHub Actions

`.github/workflows/verify.yml` is an illustrative consumer workflow. Copy it
into your application repository, replace `architecture-repository` with your
architecture repository (for example `your-org/architecture-template`), and pin
`uses:` to a released tag or commit SHA.

The Action downloads the architecture repository as a tarball, parses it as
data, inspects this checkout, writes `architecture-report/`, emits annotations
and exits with the engine code (`0` pass, `1` gate failure, `2` config error).
See [`docs/github-action.md`](../../docs/github-action.md).
