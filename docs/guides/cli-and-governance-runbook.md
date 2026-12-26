# CLI (`pik`) & Governance Operations Runbook

The `pik` command-line interface provides self-diagnostics, strict historical replay, RFC-001 lifecycle governance operations, and PostgreSQL schema provisioning.

## Installation

```bash
pip install "pyingestkit[cli]"

# Add PostgreSQL support for `pik governance` and `pik db init-schema`
pip install "pyingestkit[cli,postgres]"
```

## Typed Exit Codes

All `pik` commands return deterministic exit codes (`pyingestkit.cli.exit_codes.ExitCode`) safe for orchestrators and shell scripts:

| Code | Name | Meaning |
| :---: | :--- | :--- |
| `0` | `SUCCESS` | Command completed cleanly |
| `2` | `VALIDATION_ERROR` | Static configuration, argument or schema validation failed |
| `3` | `EXECUTION_FAILURE` | Runtime execution or publication failed |
| `4` | `SECURITY_ERROR` | Security guard violation (path traversal, secret leak) |
| `5` | `PUBLICATION_CONFLICT` | Concurrent CAS publication won; nothing was published |
| `6` | `PUBLICATION_UNCERTAIN` | Outcome is uncertain (`UNKNOWN_OUTCOME`); reconcile before retrying |
| `11` | `MISSING_OPTIONAL_DEPENDENCY` | Required optional extra (`cli`, `postgres`, `s3`, ...) is missing |
| `130` | `INTERRUPTED` | Process interrupted (`SIGINT` / Ctrl+C) |
| `141` | `BROKEN_PIPE` | Output pipe closed (`SIGPIPE`) |

---

## 1. Environment Self-Check (`pik doctor`)

```bash
pik doctor
pik doctor --json
```

Inspects Python version, installed optional extras (`http`, `postgres`, `s3`, `parquet`, `excel`, `observability`), and environment hygiene.

---

## 2. Database Schema Provisioning (`pik db`)

In production, run application workloads with a least-privilege PostgreSQL role (`auto_create_schema=False`) and provision schemas explicitly via a DBA or migration job.

### Render idempotent SQL DDL (no database connection required)

```bash
pik db render-ddl
pik db render-ddl --component target --schema analytics
pik db render-ddl --component ledger --json
```

### Apply schema idempotently

Pass the DSN through the `PIK_POSTGRES_DSN` environment variable to keep credentials out of shell history and process lists:

```bash
export PIK_POSTGRES_DSN="postgresql://dba_user:secret@db.internal:5432/warehouse"
pik db init-schema --schema public --json
```

---

## 3. RFC-001 Governance Operations (`pik governance`)

Provide the ledger DSN through `PIK_LEDGER_DSN`:

```bash
export PIK_LEDGER_DSN="postgresql://ops_user:secret@db.internal:5432/warehouse"
```

### Inspect publication operations and unresolved incidents

```bash
# List publication operations for a dataset
pik governance ops --dataset customers --json

# Check for unresolved UNKNOWN_OUTCOME operations (exits 0 if clean, 6 if unresolved exist)
pik governance unresolved --json
pik governance unresolved --dataset customers --json
```

### Manage `VersionHold` protections

```bash
# List active holds
pik governance holds --dataset customers --json

# Place an explicit hold before incident investigation
pik governance hold-add \
  --dataset customers \
  --version sha256-... \
  --store-root /var/lib/pyingest/datasets \
  --reason "incident-2026-12" \
  --json

# Release the hold once investigation concludes
pik governance hold-release \
  --dataset customers \
  --version sha256-... \
  --store-root /var/lib/pyingest/datasets \
  --json
```

### Governed CAS Rollback

Publishes a new CAS revision pointing to an existing immutable `DatasetVersion` without mutating historical bytes:

```bash
pik governance rollback \
  --dataset customers \
  --version sha256-... \
  --store-root /var/lib/pyingest/datasets \
  --json
```

Pass `--expected-revision rev-...` to enforce an explicit optimistic concurrency precondition (exits with code `5` on CAS conflict, `6` on uncertain outcome).

### Guarded Garbage Collection (dry-run by default)

`pik governance gc` runs in **plan-only mode by default** and never deletes anything unless `--apply` is explicitly passed. Current, held, unresolved and unverified versions are always protected:

```bash
# Preview eligible candidates without deleting
pik governance gc \
  --dataset customers \
  --store-root /var/lib/pyingest/datasets \
  --keep-last 3 \
  --min-age-seconds 86400 \
  --json

# Apply the guarded plan
pik governance gc \
  --dataset customers \
  --store-root /var/lib/pyingest/datasets \
  --keep-last 3 \
  --min-age-seconds 86400 \
  --apply \
  --json
```

---

## 4. Historical Replay (`pik replay --v2`)

See the [Historical Replay & Provenance Guide](historical-replay-and-provenance.md) for full details on `pik replay --v2 --publish` and exit code handling (`0`, `3`, `5`, `6`).
