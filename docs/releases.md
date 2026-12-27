# Releases and CI

## Versioning

- Current version: `0.2.0`.
- Sources kept in sync:
  - `version.txt` (root, used by Release Please `simple` release type)
  - `.release-please-manifest.json` (`{".": "0.2.0"}`)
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

## Release artifacts workflow

`.github/workflows/release-artifact.yml` runs on `release: [published]` and
`workflow_dispatch` with a `tag` input. It has two independent jobs:

- `package` (`contents: write`): builds the Python wheel/sdist with `python -m
  build`, creates a source tarball with `git archive`, and uploads all files
  to the GitHub Release with `gh release upload --clobber`.
- `container` (`contents: read`, `packages: write`): builds the Action image
  and pushes it to GitHub Container Registry as
  `ghcr.io/aros-team/architecture-verifier-action:<tag>` and `:latest`
  (stable tags only).

Because the default `GITHUB_TOKEN` release event has the usual workflow
trigger caveat, you can publish the artifacts for an existing release manually:

```bash
gh workflow run release-artifact.yml --repo Aros-Team/architecture-verifier-action \
  -f tag=v0.2.0
```

The release page then contains `architecture_verifier-<version>-py3-none-any.whl`,
the sdist, `architecture-verifier-action-<tag>.tar.gz`, and the container image
is available in GHCR when organization package permissions allow it. The
container job is marked `continue-on-error: true` so the Python/source release
assets still publish if GHCR denies package creation. The Action itself
continues to use `action.yml` + `Dockerfile` so consumers do not need registry
credentials to use it; the published artifacts provide a reproducible,
auditable distribution.

## Action pinning

Consumers should pin `uses: Aros-Team/architecture-verifier-action@vX.Y.Z`
(or a full commit SHA for maximum immutability). The Docker Action is built
from the `Dockerfile` at the referenced ref; publishing the GHCR image is an
additional release artifact, not a requirement for consumers. Update
`architecture-ref` independently to the architecture repository release tag
you want to enforce.
