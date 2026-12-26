# ADR-061 - Trunk-Based Branching Model and No Permanent `develop` Branch

Status: Accepted for **PyIngestKit 2.x**.

## Context

PyIngestKit is a versioned Python framework distributed as immutable SemVer packages on PyPI.
Releases are triggered strictly by annotated `vX.Y.Z` (or pre-release `vX.Y.ZrcN`) Git tags via
`.github/workflows/publish-pypi.yml`, not by commits landing on `main`.

Historically, dozens of merged feature, release, documentation and Dependabot branches accumulated on
`origin`, creating noise and confusion about which branches carried active work. At the same time,
introducing a permanent GitFlow `develop` branch was evaluated and rejected.

## Decision

### 1. Exactly two permanent branches exist on `origin`

- `main`: the single integration and release-ready trunk. Every change lands on `main` through a
  qualified Pull Request.
- `gh-pages`: the published MkDocs documentation branch, updated exclusively by
  `.github/workflows/docs.yml` (`mike`) and never edited manually.

### 2. No permanent `develop` branch

PyIngestKit explicitly does **not** maintain a long-lived `develop` branch:

- Merging to `main` does not automatically publish a release to PyPI; `main` already serves as the
  continuous integration trunk between release tags.
- Pre-release qualification uses immutable release-candidate tags (`vX.Y.Zrc1`) rather than a second
  long-lived integration branch.
- Maintaining `develop` alongside `main` would duplicate CI/security/Dependabot configuration,
  require manual back-merges after every hotfix, and introduce merge-target errors without providing
  an operational staging benefit (unlike a continuously deployed SaaS web service).

### 3. Short-lived typed branches with automatic cleanup

All active work uses short-lived branches created from up-to-date `main`:

- `feat/<topic>` for new capabilities or roadmap lots
- `fix/<topic>` for bug fixes and security hardening
- `chore/<topic>` for repository hygiene, CI and dependency maintenance
- `docs/<topic>` for documentation, RFCs and ADRs
- `release/vX.Y.Z` for final version bumps, changelog dating and release notes

Repository setting `delete-branch-on-merge` is enabled so merged PR branches are removed from
`origin` automatically.

### 4. On-demand maintenance branches (`support/<X.Y>`)

A maintenance branch such as `support/2.2` is created **only when needed** to backport a critical
fix to an older minor release line after `main` has moved on to a newer minor version.

### 5. Local post-merge hygiene

After merging a PR, contributors synchronize and prune locally:

```bash
git checkout main && git pull --ff-only && git fetch --prune
git branch -d <merged-branch>
```

## Consequences

- `origin` remains clean and predictable (`main` and `gh-pages` only outside active PRs).
- `main` is always kept releasable by automated CI gates without dual-branch drift.
- Backport complexity is paid only when an actual older-line security or correctness patch is needed.
- Pre-releases remain explicitly versioned and auditable via `vX.Y.ZrcN` tags.
