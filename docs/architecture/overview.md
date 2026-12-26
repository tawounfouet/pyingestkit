# Architecture Overview

PyIngestKit 2.x is a focused hexagonal batch ingestion framework. It owns **how to ingest safely**; an external orchestrator owns **when to run**.

```text
External orchestrator (Airflow / Dagster / Prefect / cron)
        |
        v
IngestionDefinition
        |
        v
IngestionRuntime.run(...)  ----->  RuntimeObserver (fail-safe events / JSON logs / OTel)
        |
        +-- SourceConnector (Filesystem / HTTP + SSRF + OAuth / Paginated HTTP)
        |      -> immutable RAW ArtifactReference (Filesystem / S3 + multipart)
        |
        +-- Decoder (CSV / JSON(L) / Parquet / Excel + StreamingDecoder batches)
        |      -> validation & quality evidence
        |
        +-- DatasetVersionStore (Filesystem / S3)
        |      -> content-addressed immutable DatasetVersion
        |
        +-- Explicit downstream actions
               |-- ConditionalDatasetPublisher + PublicationLedger (CAS / RFC-001)
               |-- DatasetTargetV2 (PostgreSQL COPY staging / UPSERT / MERGE)
               |-- StrictReplaySession (historical RAW reconstruction)
               +-- RetentionPlanner + Guarded GC + GovernedRollbackService
```

## Core boundaries & hexagonal isolation

All provider boundaries are expressed through framework-owned Protocols in `src/pyingestkit/ports/`:

- **Frozen 2.0 core ports**: `SourceConnector`, `Decoder`, `ArtifactStore`, `DatasetVersionStore`, `DatasetPublisher`, `DatasetVersionMaterializerV2`, `DatasetTargetV2`.
- **Additive 2.1 governance ports**: `PublicationLedger`, `ConditionalDatasetPublisher`, `DatasetVersionGarbageCollector`.
- **Additive 2.3 operational & scale ports**: `RuntimeObserver` (`pyingestkit.observability`), `StreamingArtifactStore`, `StreamingDecoder` (`pyingestkit.ports.streaming`).

Architecture tests (`tests/architecture/`) enforce that `domain/`, `ports/`, `observability/` and `application/` never import physical SDKs (`boto3`, `botocore`, `psycopg`, `sqlalchemy`, `httpx`, `pyarrow`, `openpyxl`, `opentelemetry`).

## Lifecycle invariants

```text
ArtifactStore       != DatasetVersionStore
Physical write      != governed CAS publication
DatasetVersion      != provider object version / ETag
UNKNOWN_OUTCOME     -> reconciliation required (never blind retry)
Replay              != live source reacquisition
PyIngestKit         != external orchestrator
```

- **Frozen 2.x root**: `pyingestkit.__all__` remains strictly limited to 11 symbols.
- **RFC-001 CAS governance**: exactly one writer wins for a given `expected_revision`; framework-owned revisions prevent ABA; current, held, unresolved and unverified versions are protected from GC; rollback publishes a new CAS revision pointing to an existing immutable version without mutating bytes.
- **Fail-safe observability**: observer exceptions are isolated and can never fail an ingestion run.

## Transformation boundary

Business-domain transformation stays outside the ingestion core. Optional PyTransformKit integration exchanges portable references rather than live SDK clients or in-memory DataFrames:

```text
PyIngestKit DatasetVersionReference
  -> portable ResourceReference
  -> PyTransformKit InputBinding
  -> transformation output resource
  -> PyIngestKit governed DatasetVersion
  -> explicit CAS publication
```

## Product boundary

PyIngestKit intentionally does not absorb distributed scheduling, worker fleets, generic DAG orchestration, IAM, data catalog/UI or cloud provisioning into its core runtime.

## Further reading

- [V2 Public API Reference](../reference/api-v2.md)
- [Provider Compatibility Matrix](../reference/provider-compatibility-v2.md)
- [RFC-001 Publication & Lifecycle Governance](../rfc/RFC-001-publication-lifecycle-governance.md)
- [RFC-002 Async Runtime & Streaming](../rfc/RFC-002-async-runtime-and-streaming.md)
- [ADR Index (ADR-001 to ADR-062)](../adr/README.md)
