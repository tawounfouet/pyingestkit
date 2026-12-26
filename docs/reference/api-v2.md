# V2 Public API Reference

This page documents the maintained PyIngestKit 2.x public Python API generated directly from source docstrings via `mkdocstrings`.

- **Frozen 2.x root (`pyingestkit`)**: strictly 11 symbols (`ArtifactReference`, `DatasetVersion`, `DatasetVersionReference`, `IngestionDefinition`, `IngestionResult`, `IngestionRun`, `IngestionRunId`, `IngestionRuntime`, `PublishedDataset`, `ResourceReference`, `Source`).
- **Qualified additive namespaces**: governance (`pyingestkit.governance`), observability (`pyingestkit.observability`), decoders (`pyingestkit.decoders`), streaming ports (`pyingestkit.ports.streaming`), and physical adapters (`pyingestkit.adapters.*`).

For provider qualification status and optional extras, see the [Provider Compatibility Matrix](provider-compatibility-v2.md).

---

## Frozen 2.x Package Root

::: pyingestkit
    options:
      members: true
      show_root_heading: true
      show_source: false
      inherited_members: false

## Lifecycle Governance (`pyingestkit.governance`)

::: pyingestkit.governance
    options:
      members: true
      show_root_heading: true
      show_source: false

## Observability (`pyingestkit.observability`)

::: pyingestkit.observability
    options:
      members: true
      show_root_heading: true
      show_source: false

## V2 Decoders (`pyingestkit.decoders`)

::: pyingestkit.decoders
    options:
      members: true
      show_root_heading: true
      show_source: false

## Streaming Ports (`pyingestkit.ports.streaming`)

::: pyingestkit.ports.streaming
    options:
      members: true
      show_root_heading: true
      show_source: false

## Filesystem Adapters (`pyingestkit.adapters.filesystem`)

::: pyingestkit.adapters.filesystem
    options:
      members: true
      show_root_heading: true
      show_source: false

## HTTP Adapters (`pyingestkit.adapters.http`)

::: pyingestkit.adapters.http
    options:
      members: true
      show_root_heading: true
      show_source: false

## S3 Adapters (`pyingestkit.adapters.s3`)

::: pyingestkit.adapters.s3
    options:
      members: true
      show_root_heading: true
      show_source: false

## PostgreSQL Adapters (`pyingestkit.adapters.postgres`)

Install the `[postgres]` extra (`SQLAlchemy`, `psycopg[binary]`) to import PostgreSQL adapters:

- `pyingestkit.adapters.postgres.PostgresTargetV2` - transactional bulk `COPY` staging with `APPEND`, `REPLACE`, `TRUNCATE_LOAD`, `UPSERT`, `MERGE`, `auto_create_schema`, `ensure_schema()`, and `render_ddl_sql()`.
- `pyingestkit.adapters.postgres.PostgresPublicationLedger` - durable RFC-001 lifecycle ledger and replay lineage store (`auto_create_schema`, `ensure_schema()`, `render_ddl_sql()`).
- `pyingestkit.adapters.postgres.PostgresConnectionPolicy` - explicit pool sizing (`pool_size`, `max_overflow`, `pool_timeout_seconds`, `pool_recycle_seconds`) and timeouts (`connect_timeout_seconds`, `statement_timeout_ms`, `lock_timeout_ms`, `application_name`).

See [PostgreSQL Staging, UPSERT/MERGE & Production Ops](../guides/postgres-upsert-merge-and-staging.md).
