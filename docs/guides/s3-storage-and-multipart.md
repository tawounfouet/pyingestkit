# S3 Object Storage, Client Policies & Multipart Create-Once

PyIngestKit V2 supports AWS S3 and S3-compatible object stores (MinIO, Cloudflare R2, Ceph) through the optional `[s3]` extra (`boto3`).

```bash
pip install "pyingestkit[s3]"
```

---

## 1. S3 Components in V2

| Class (`pyingestkit.adapters.s3`) | Role |
| :--- | :--- |
| `S3ArtifactStoreV2` | Create-once immutable RAW and run artifacts (`IfNoneMatch="*"`) with SHA-256 metadata verification |
| `S3DatasetVersionStoreV2` | Immutable content-addressed `DatasetVersion` snapshots and version metadata |
| `S3ConditionalDatasetPublisher` | RFC-001 Compare-and-Swap publication backed by provider-enforced conditional writes and endpoint capability probing |
| `S3DatasetVersionGarbageCollector` | Guarded deletion of eligible versions bound to a verified `GarbageCollectionPlan` |
| `S3ClientPolicy` | Explicit timeout, connection pool, retry mode and multipart upload settings |

---

## 2. Configuring `S3ClientPolicy`

In production, always set explicit network timeouts, connection pool bounds and retry policies instead of relying on default `botocore` settings:

```python
from pyingestkit.adapters.s3 import (
    S3ArtifactStoreV2,
    S3ClientPolicy,
    S3DatasetVersionStoreV2,
)

s3_policy = S3ClientPolicy(
    connect_timeout_seconds=5.0,
    read_timeout_seconds=60.0,
    max_pool_connections=20,
    max_attempts=4,
    retry_mode="adaptive",
    multipart_threshold_bytes=64 * 1024 * 1024,  # 64 MiB
    multipart_chunk_bytes=8 * 1024 * 1024,       # 8 MiB (>= 5 MiB S3 minimum)
)

artifacts = S3ArtifactStoreV2(
    bucket="my-data-lake",
    prefix="pyingest/prod",
    region_name="eu-west-1",
    client_policy=s3_policy,
)

versions = S3DatasetVersionStoreV2(
    bucket="my-data-lake",
    prefix="pyingest/prod",
    region_name="eu-west-1",
    client_policy=s3_policy,
)
```

For MinIO, Cloudflare R2 or Ceph, pass `endpoint_url="https://..."`. Endpoint URLs must never embed credentials (`user:pass@host` is rejected at construction time).

---

## 3. Automatic Create-Once Multipart Upload

When `S3ArtifactStoreV2.put(...)` stores an object whose size is `>= multipart_threshold_bytes` (64 MiB by default):

1. `S3ObjectIOV2` initiates a multipart upload (`create_multipart_upload`) carrying `pyingestkit-sha256` and `pyingestkit-kind` metadata.
2. Parts are uploaded in `multipart_chunk_bytes` slices (minimum 5 MiB per S3 specification).
3. Finalization uses `complete_multipart_upload(..., IfNoneMatch="*")` to preserve create-once immutability (a `412 PreconditionFailed` race returns `CONFLICT` without overwriting).
4. If any part upload or completion fails, `abort_multipart_upload` is invoked automatically to prevent orphaned parts from accumulating storage charges.

## 4. Governed CAS Publication on S3

`S3ConditionalDatasetPublisher` probes the S3 endpoint on initialization to confirm conditional write support (`IfNoneMatch` / `IfMatch`) and fails closed (`S3ConditionalWriteCapabilityErrorV2`) if the endpoint cannot enforce atomic CAS semantics. Pair it with `PostgresPublicationLedger` for crash/restart recovery across hosts.
