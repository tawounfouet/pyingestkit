# ADR-062 - `main` Branch Protection Matrix and Immutable Release Tags

Status: Accepted for **PyIngestKit 2.x**.

## Context

PyIngestKit 2.x enforces strict architectural invariants (frozen 11-symbol root, hexagonal layer
isolation, immutable contract fixtures, Python 3.11-3.14 compatibility, PostgreSQL and S3 E2E
qualification, and SLSA/Sigstore OIDC release provenance).

An audit of the repository's GitHub settings after `v2.2.1` revealed two governance gaps:

1. The legacy `main` branch protection rule only required five V1-era checks (`test (3.11..3.13)`,
   `audit`, `stable-release-gate`), leaving Python 3.14, all V2 architecture baselines,
   `v2-package-baseline`, `postgres-e2e`, `s3-e2e` and conversation resolution unguarded.
2. Release tags (`refs/tags/v*`) had no GitHub Ruleset preventing deletion or force-repointing, even
   though `.github/workflows/publish-pypi.yml` and Sigstore attestations rely on strict tag
   immutability.

## Decision

### 1. Required status checks on `main`

Branch protection on `main` enforces `strict: true` (branch must be up to date with `main` before
merging), `required_conversation_resolution: true`, `allow_force_pushes: false`, and
`allow_deletions: false`, with the following 13 required status checks:

- `test (3.11)`, `test (3.12)`, `test (3.13)`, `test (3.14)`
- `v2-architecture-baseline (3.11)`, `v2-architecture-baseline (3.12)`,
  `v2-architecture-baseline (3.13)`, `v2-architecture-baseline (3.14)`
- `v2-package-baseline`
- `postgres-e2e`
- `s3-e2e`
- `audit` (Security workflow)
- `stable-release-gate`

### 2. Path-filtered workflows are not required status checks

`.github/workflows/docs.yml` (`Docs / build`) triggers on `pull_request` with an explicit `paths:`
filter (`docs/**`, `src/**`, `mkdocs.yml`, `pyproject.toml`, `Makefile`). Because GitHub does not
emit a check run when no filtered paths change, `build` is intentionally excluded from `main`'s
required status checks while the `paths:` filter remains active; otherwise PRs touching only `tests/`
or CI configuration would stall indefinitely in `Expected` state.

### 3. Immutable release tags via GitHub Ruleset

An active repository tag Ruleset (`protect-release-tags`) targets `refs/tags/v*` and enforces:

- `deletion` blocked
- `update` blocked
- `non_fast_forward` blocked

Once a release tag `vX.Y.Z` is pushed, it is permanently immutable. Any post-release fix must be
shipped under a new patch version (`vX.Y.(Z+1)`).

### 4. Grouped Dependabot maintenance

`.github/dependabot.yml` groups `docs-toolchain` and `github-actions` updates to prevent concurrent
conflicting PRs on shared manifests (`docs/requirements.txt`, `.github/workflows/publish-pypi.yml`)
and explicitly ignores known incompatible ranges (such as `pymdown-extensions >= 12.2` while
incompatible with `mkdocs-material`).

## Consequences

- Every PR targeting `main` is verified across Python 3.11-3.14, hexagonal boundaries, built-wheel
  smoke tests, real PostgreSQL and S3 containers, and security scanning before merge.
- Published release tags cannot be moved or deleted, preserving PyPI OIDC and Sigstore provenance
  integrity.
- Adding or renaming any required job in `.github/workflows/ci.yml` requires updating `main` branch
  protection in lockstep.
