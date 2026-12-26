# PyIngestKit

<p align="center">
  <img src="assets/brand/pyingestkit-logo-horizontal.png" alt="PyIngestKit logo" width="460">
</p>

<p align="center">
  <strong>From any source to reliable datasets.</strong><br>
  <code>Acquire</code> &nbsp;->&nbsp; <code>Preserve RAW</code> &nbsp;->&nbsp; <code>Validate</code> &nbsp;->&nbsp; <code>Publish</code>
</p>

---

PyIngestKit is a focused Python framework for acquiring external data, preserving durable RAW evidence, decoding and validating it, producing immutable content-addressed dataset versions, and publishing or materializing them explicitly.

!!! success "Stable 2.x line"
    The current stable release is **PyIngestKit 2.2.1** (with upcoming 2.3 production-readiness enhancements on the 2.x line). The frozen 2.0 package root (11 symbols), `IngestionRuntime.run(...)`, provider Protocols and 2.1 RFC-001 governance contracts remain backwards-compatible across 2.x.

[Install 2.x](getting-started/installation.md){ .md-button .md-button--primary }
[2.x Quickstart](getting-started/quickstart.md){ .md-button }
[CLI (`pik`) Runbook](guides/cli-and-governance-runbook.md){ .md-button }
[V2 API Reference](reference/api-v2.md){ .md-button }

## What PyIngestKit owns

PyIngestKit owns **how to ingest**. External orchestrators (Airflow, Dagster, Prefect) own **when to run**.

```text
Source (Filesystem / HTTP / Paginated HTTP)
  -> acquisition (SSRF & OAuth 2.0 hardened)
  -> durable immutable RAW ArtifactReference (Filesystem / S3 multipart)
  -> Decoder (CSV / JSON(L) / Parquet / Excel + chunked streaming)
  -> validation / quality evidence
  -> immutable DatasetVersion
  -> explicit CAS publication (Memory / PostgreSQL ledger) or target materialization (PostgreSQL UPSERT/MERGE)
  -> strict replay, retention holds, guarded GC & governed rollback
```

It is intentionally not a scheduler, distributed worker platform, generic DAG engine, IAM system, data catalog or cloud-provisioning framework.

## Production 2.x capabilities

- **Frozen 2.x root** centered on `IngestionDefinition`, `IngestionRuntime`, `Source` and portable references;
- **Durable immutable RAW evidence** on Filesystem or S3-compatible object storage (including create-once multipart upload);
- **Bounded V2 decoders**: CSV, JSON/JSONL, Apache Parquet (`[parquet]`) and read-only Excel `.xlsx` (`[excel]`), plus additive chunked streaming (`decode_batches()`);
- **Hardened HTTP(S) acquisition** (`[http]`): anti-SSRF / DNS-rebinding protection, public `SsrfSafeHttpTransport`, explicit proxy policy, OAuth 2.0 token lifecycle, safe `POST`/`PUT` and cross-origin redirect handling, and composable pagination (`Link`, cursor, offset/limit);
- **Transactional PostgreSQL materialization** (`[postgres]`): `APPEND`, `REPLACE`, `TRUNCATE_LOAD`, `UPSERT` and `MERGE` via temp staging `COPY`, atomic destination-serialized idempotence, `PostgresConnectionPolicy` timeouts/pools, and separated DDL (`auto_create_schema=False`, `ensure_schema()`, `render_ddl_sql()`);
- **RFC-001 lifecycle governance**: Memory/PostgreSQL `PublicationLedger`, Filesystem/S3 CAS publication, `VersionHold`, guarded GC, governed rollback and `UNKNOWN_OUTCOME` reconciliation;
- **Provider-neutral V2 observability** (`pyingestkit.observability`): fail-safe `RuntimeObserver`, `StdlibJsonLogObserver`, `CompositeObserver`, and optional `OpenTelemetryObserver` (`[observability]`);
- **Operational CLI `pik`** (`[cli]`): `pik doctor`, `pik replay --v2 --publish`, `pik governance` (`ops`, `unresolved`, `holds`, `rollback`, `gc`) and `pik db` (`render-ddl`, `init-schema`) with typed exit codes.

## Practical guides

- [Decoders & Streaming (CSV, JSON, Parquet, Excel)](guides/decoders-and-streaming.md)
- [HTTP Acquisition, OAuth, Pagination & SSRF Hardening](guides/http-acquisition-and-ssrf-hardening.md)
- [PostgreSQL Staging, UPSERT/MERGE & Production Ops](guides/postgres-upsert-merge-and-staging.md)
- [S3 Object Storage, Policies & Multipart](guides/s3-storage-and-multipart.md)
- [Historical Replay & Provenance](guides/historical-replay-and-provenance.md)
- [Observability & Production Operations](guides/observability-and-production-ops.md)
- [CLI (`pik`) & Governance Runbook](guides/cli-and-governance-runbook.md)

## Reference, architecture & governance

- [V2 Public API Reference](reference/api-v2.md)
- [Provider Compatibility Matrix](reference/provider-compatibility-v2.md)
- [Architecture Overview](architecture/overview.md)
- [RFC-001 Publication & Lifecycle Governance](rfc/RFC-001-publication-lifecycle-governance.md)
- [RFC-002 Async Runtime & Streaming](rfc/RFC-002-async-runtime-and-streaming.md)
- [ADR Index (ADR-001 to ADR-062)](adr/README.md)

## Migrating existing V1 applications

PyIngestKit 2.0 is a major-version boundary. V1 `Job / Pipeline / Step / Runner` execution semantics are not aliases for the V2 runtime. Use the [V1 to V2 migration guide](guides/migrate-v1-to-v2.md) to plan and verify migration. Historical V1.x documentation remains accessible under **Releases > Historical V1.x**.

## Documentation versions

The online documentation is versioned with **Mike** and published automatically from `main`:

- `latest` points to the current maintained **2.x** minor documentation line;
- `1.0` preserves the historical V1 stable documentation line.
