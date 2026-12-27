# Releases and CI

## Versioning

- Current version: `0.1.0`.
- Sources kept in sync:
  - `version.txt` (root, used by Release Please `simple` release type)
  - `.release-please-manifest.json` (`{".": "0.1.0"}`)
  - `release-please-config.json` (`package-name: architecture-verifier-action`,
    `bump-minor-pre-major: true`, generic `extra-files` for `pyproject.toml`
    and `src/architecture_verifier/__init__.py`, marked with
    `# x-release-please-version`)
  - `pyproject.toml` and `architecture_verifier.__version__`
- Tags are `vX.Y.Z` with no component prefix (`include-component-in-tag: false`).
- Before 1.0, features bump the minor version and fixes bump the patch
  (`bump-minor-pre-major: true`).
- The verifier supports architecture `spec_version >=1.0.0 <2.0.0`; the
  architecture repository has its own independent version.

## Release Please workflow

`.github/workflows/release-please.yml` runs on pushes to `main` and
`workflow_dispatch` with:

```yaml
permissions:
  contents: write
  pull-requests: write
```

It calls `googleapis/release-please-action@v4` with
`release-please-config.json` and `.release-please-manifest.json`. It opens or
updates a release PR from Conventional Commit messages (`feat:`, `fix:`,
`feat!:`/`BREAKING CHANGE`), and on merge creates the tag `vX.Y.Z` and a GitHub
Release. Use a `RELEASE_PLEASE_TOKEN` secret (PAT or GitHub App token) if
release events must trigger other workflows; otherwise the default
`GITHUB_TOKEN` is used.

Typical release flow:

1. Merge changes to `main` (PRs).
2. Review and merge the Release Please PR (version + `CHANGELOG.md`).
3. Release Please tags the merge commit `vX.Y.Z` and publishes release notes.
4. Consumers pin the new tag or commit SHA in `uses:` and
   `architecture-ref`.

## CI workflow

`.github/workflows/ci.yml` runs on pushes to `main` and pull requests with
`permissions: contents: read`:

- `test`: Python 3.12, `pip install -e ".[dev]"`, `pytest`, `mypy`.
- `docker-build`: `docker build -t architecture-verifier-action:ci .`.

The pytest suite covers unit tests, parser/inspector tests, the 10 annotation
acceptance scenarios, CLI end-to-end runs against `examples/consumer-demo`,
and Action entrypoint integration against a local HTTP tarball server
(including a subprocess run).

## Action pinning

Consumers should pin `uses: Aros-Team/architecture-verifier-action@vX.Y.Z`
(or a full commit SHA for maximum immutability). The Docker Action is built
from the `Dockerfile` at the referenced ref; no prebuilt registry image is
required. Update `architecture-ref` independently to the architecture
repository release tag you want to enforce.
