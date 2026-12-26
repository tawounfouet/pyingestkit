# RFC-002 - Asynchronous Runtime Execution & Streaming Boundaries

- **Status:** Draft (Architecture Review Candidate)
- **Date:** 2026-12-26
- **Baseline:** PyIngestKit 2.3.x / LOT-41
- **Related:** `RFC-001-publication-lifecycle-governance.md`, `docs/roadmap/post-2.0-scope-review.md`

---

## 1. Motivation

PyIngestKit 2.0-2.3 provides a strictly synchronous execution model (`IngestionRuntime.run`) optimized for deterministic batch ingestion under external orchestrators (Airflow, Dagster, Prefect).

Two scale pressures emerge in high-throughput production workloads:
1. **Large single payloads (> 100-200 MiB)**, addressed additively in LOT-41 via `pyingestkit.ports.streaming` (`RecordBatch`, `VerifiedHashStream`, `StreamingDecoder`, chunked `COPY` and S3 multipart create-once uploads).
2. **High-concurrency I/O fan-out** (acquiring dozens of remote HTTP endpoints or object-storage artifacts concurrently inside a single worker process).

This RFC specifies the invariants required before introducing any asynchronous runtime surface in a future minor release (`2.4+`).

---

## 2. Non-Negotiable Constraints

1. **Frozen 2.0 Synchronous Root:** `pyingestkit.__all__` (11 symbols) and `IngestionRuntime.run(...)` MUST remain untouched and strictly synchronous.
2. **Separate Qualified Namespace:** Any future async API MUST live in a dedicated namespace (`pyingestkit.aio` or `pyingestkit.async_runtime`) with explicit `AsyncSourceConnector`, `AsyncArtifactStore`, and `AsyncIngestionRuntime` protocols.
3. **No Implicit Sync-over-Async or Async-over-Sync Bridges:** Hidden thread-pool wrappers inside core ports mask backpressure and complicate cancellation semantics.

---

## 3. Cancellation & `OutcomeUncertainty` Semantics

In Python `asyncio`, any awaited I/O call can be interrupted by `asyncio.CancelledError`:

- **Before side effect (read-only acquisition, pre-write validation):** cancellation MUST emit `FailureCategory.CANCELLED` with `OutcomeUncertainty.KNOWN`.
- **During mutating side effect (HTTP `POST`/`PUT`, S3 `CompleteMultipartUpload`, CAS pointer commit, PostgreSQL `COMMIT`):** cancellation MUST record `OutcomeUncertainty.UNKNOWN` or `OutcomeUncertainty.REQUIRES_RECONCILIATION` in the lifecycle ledger before re-raising `CancelledError`. Blind automatic retry is strictly forbidden.
- **Resource cleanup:** HTTP transports, multipart uploads (`abort_multipart_upload`) and DB connections MUST clean up inside `try/finally` shielded blocks when safe.

---

## 4. Go / No-Go Criteria Before Implementation

Implementation of `AsyncIngestionRuntime` should only start once:
1. Benchmarks demonstrate a measurable throughput advantage over external `ThreadPoolExecutor` / orchestrator task parallelism for target workloads.
2. Native async drivers (`httpx.AsyncClient`, `psycopg.AsyncConnection`) have full conformance suites equivalent to the synchronous LOT-19 matrix.
3. Crash/cancellation fault-injection tests prove zero silent double-publication under `asyncio.CancelledError`.
