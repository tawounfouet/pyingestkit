# PyIngestKit 2.x Provider Compatibility Matrix

This matrix covers the frozen PyIngestKit 2.0 provider baseline, the additive 2.1 governance
providers, and the 2.2/2.3 operational, format and scale adapters. Capability claims are backed by
automated conformance and integration tests rather than structural typing alone.

| Provider / boundary | Contract | Dependency profile | 2.x verification evidence |
| :--- | :--- | :--- | :--- |
| Local file source | `SourceConnector` | base | architecture + V2 integration tests |
| HTTP(S) source (SSRF + OAuth 2.0 + proxy) | `SourceConnector` | `[http]` (`httpx`, `httpcore`) | real HTTPS server (`trustme`), SSRF, OAuth, redirect & retry tests |
| Paginated HTTP(S) source (`Link`, cursor, offset) | `SourceConnector` | `[http]` | unit pagination, cycle detection & truncation guard tests |
| CSV / JSON(L) decoders (+ `decode_batches`) | `Decoder`, `StreamingDecoder` | base | decoder conformance + streaming SHA-256 verification tests |
| Apache Parquet decoder (+ `decode_batches`) | `Decoder` | `[parquet]` (`pyarrow`) | row-group bounded decoding, projection, limits & runtime E2E tests |
| Excel `.xlsx` decoder (read-only) | `Decoder` | `[excel]` (`openpyxl`) | sheet selection, limits, integrity & runtime E2E tests |
| Filesystem artifact store (+ `open_stream`) | `ArtifactStore`, `StreamingArtifactStore` | base | artifact conformance + clean-wheel smoke + streaming tests |
| S3-compatible artifact store (+ multipart create-once) | `ArtifactStore` | `[s3]` (`boto3`) | S3 cross-host replay + multipart threshold & abort tests |
| Filesystem dataset-version store | `DatasetVersionStore` | base | version-store conformance |
| S3-compatible dataset-version store | `DatasetVersionStore` | `[s3]` (`boto3`) | S3 cross-host replay + `S3ClientPolicy` tests |
| PostgreSQL target (`APPEND`/`REPLACE`/`TRUNCATE`/`UPSERT`/`MERGE`) | `DatasetTargetV2` | `[postgres]` (`SQLAlchemy`, `psycopg`) | PostgreSQL 16 E2E, parallel concurrency, idempotence & `PostgresConnectionPolicy` tests |
| Resource materializer | `DatasetVersionMaterializerV2` | base / format-specific | Customer 360 E2E |
| PyTransformKit bridge | public anti-corruption layer | optional sibling install | pinned integration + Customer 360 |
| In-memory lifecycle ledger | `PublicationLedger` | base | shared ledger conformance |
| PostgreSQL lifecycle ledger (`auto_create_schema`, `ensure_schema`) | `PublicationLedger`, `ReplayLineageLedger` | `[postgres]` | restart + transaction E2E + DDL rendering tests |
| Filesystem conditional publisher | `ConditionalDatasetPublisher` | base | inter-process CAS, ABA, lock-timeout, reconciliation |
| S3 conditional publisher | `ConditionalDatasetPublisher` | `[s3]` (`boto3`) | endpoint capability probe, provider CAS races, reconciliation |
| Filesystem / S3 version GC | `DatasetVersionGarbageCollector` | base / `[s3]` | stale-plan, confinement, uncertain-delete reconciliation |
| Governed rollback | `GovernedRollbackService` | provider-composed | File/S3 + PostgreSQL rollback qualification |
| Runtime observability (`StdlibJsonLogObserver`, `CompositeObserver`) | `RuntimeObserver` | base | fail-safe runtime event & redaction tests |
| OpenTelemetry metrics bridge | `RuntimeObserver` | `[observability]` (`opentelemetry-api`) | dynamic SDK loading + meter unit tests |
| `pik` CLI (`doctor`, `replay`, `governance`, `db`) | CLI exit-code contract | `[cli]` (`typer`, `rich`, `SQLAlchemy`) | CLI bootstrap, exit codes, replay & governance unit tests |

## Compatibility rules

- Providers MUST implement the framework-owned Protocol and pass the relevant behavioral/conformance suite.
- The base installation remains provider-neutral: optional SDKs are never imported unless explicitly selected.
- S3 qualification targets S3-compatible endpoints (AWS S3, MinIO, Cloudflare R2, Ceph). Conditional publication requires provider-enforced conditional writes and fails closed when unavailable.
- PostgreSQL qualification targets PostgreSQL 16 in CI; production roles without DDL privileges should run with `auto_create_schema=False` after provisioning tables via `pik db init-schema` or `ensure_schema()`.
