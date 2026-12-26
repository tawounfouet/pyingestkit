# Observability & Production Operations

PyIngestKit 2.x exposes a zero-dependency observability boundary (`pyingestkit.observability`) alongside explicit operational policies for PostgreSQL and S3 adapters.

---

## 1. Runtime Observability (`pyingestkit.observability`)

Pass any `RuntimeObserver` implementation to `IngestionRuntime(..., observer=...)`.

Key guarantees:
- **Zero overhead when unused**: when `observer=None`, no events are allocated.
- **Fail-safe isolation**: any exception raised by an observer is caught and never fails an ingestion run.
- **Secret-safe attributes**: `RuntimeEvent` rejects sensitive attribute keys (`token`, `secret`, `password`, `api_key`, etc.) at construction time.

### Structured JSON logs (stdlib, no extra dependency)

```python
import logging
from pyingestkit import IngestionRuntime
from pyingestkit.observability import StdlibJsonLogObserver

observer = StdlibJsonLogObserver(logger=logging.getLogger("pyingestkit.prod"))

runtime = IngestionRuntime(
    sources=sources,
    decoders=decoders,
    artifacts=artifacts,
    versions=versions,
    publisher=publisher,
    observer=observer,
)
```

Every stage (`run`, `acquire`, `raw_persist`, `decode`, `validate`, `version`, `publish`) emits `started`, `completed` (with `duration_ms`), or `failed` (with `error_code`) JSON records correlated by `ingestion_run_id` and `correlation_id`.

### OpenTelemetry metrics & fan-out (`[observability]` extra)

```bash
pip install "pyingestkit[observability]"
```

```python
from pyingestkit.observability import (
    CompositeObserver,
    OpenTelemetryObserver,
    StdlibJsonLogObserver,
)

observer = CompositeObserver([
    StdlibJsonLogObserver(),
    OpenTelemetryObserver(meter_name="my-data-platform.ingest"),
])
```

`OpenTelemetryObserver` records:
- Counter `pyingestkit.runtime.events` (attributes: `stage`, `kind`, `dataset`, `status`, `error_code`)
- Histogram `pyingestkit.runtime.stage.duration_ms` (unit: `ms`)

---

## 2. Production PostgreSQL Operations

### Explicit connection pools and SQL timeouts

Use `PostgresConnectionPolicy` to bound pool size and prevent runaway queries or lock waits:

```python
from pyingestkit.adapters.postgres import (
    PostgresConnectionPolicy,
    PostgresPublicationLedger,
    PostgresTargetV2,
)

pg_policy = PostgresConnectionPolicy(
    pool_size=5,
    max_overflow=10,
    pool_timeout_seconds=30.0,
    pool_recycle_seconds=1800,
    connect_timeout_seconds=10,
    statement_timeout_ms=60_000,
    lock_timeout_ms=10_000,
    application_name="orders-ingest",
)
```

*(If your deployment connects through PgBouncer in transaction pooling mode and rejects startup `options`, leave `statement_timeout_ms=None` and `lock_timeout_ms=None`.)*

### Least-privilege runtime roles (`auto_create_schema=False`)

1. Provision schema tables once with a DBA/migration role using [`pik db init-schema`](cli-and-governance-runbook.md#2-database-schema-provisioning-pik-db) (or `ensure_schema()` / `render_ddl_sql()`).
2. Run ingestion workers with `auto_create_schema=False` so application roles only need DML (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `CREATE TEMP`):

```python
ledger = PostgresPublicationLedger(
    dsn=app_dsn,
    connection_policy=pg_policy,
    auto_create_schema=False,
)

target = PostgresTargetV2(
    target_id="warehouse.primary",
    dsn=app_dsn,
    default_schema="public",
    connection_policy=pg_policy,
    auto_create_schema=False,
)
```

If `_pyingest_target_loads` is missing or missing `reconciliation_fingerprint`, `PostgresTargetV2.load()` fails closed with `target.postgres.admission_unavailable` without issuing DDL.

---

## 3. Production S3 Operations

Configure explicit timeouts, retry modes and multipart thresholds via `S3ClientPolicy`. See [S3 Object Storage, Policies & Multipart](s3-storage-and-multipart.md).
