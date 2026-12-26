# Decoders & Bounded Streaming (CSV, JSON, Parquet, Excel)

PyIngestKit V2 decoders convert integrity-verified RAW bytes into immutable `DecodedRecord` values and `SchemaEvidence` while enforcing explicit resource bounds (`DecoderLimits`: `max_bytes`, `max_rows`, `max_columns`, `max_field_chars`, `max_nesting_depth`).

---

## 1. Built-in V2 Decoders

| Decoder | Extra | Formats | Highlights |
| :--- | :--- | :--- | :--- |
| `CsvDecoder` | base | `csv` | Stdlib `csv.reader`, configurable delimiter/quote/BOM, supports `decode_batches()` |
| `JsonDecoder` | base | `json`, `jsonl` | Strict duplicate-key rejection, `JsonMode.JSON` and `JsonMode.NDJSON`, supports `decode_batches()` for JSONL |
| `ParquetDecoder` | `[parquet]` (`pyarrow`) | `parquet` | Row-group bounded reading, optional `columns` projection, fail-fast row/column limit check before materializing |
| `ExcelDecoder` | `[excel]` (`openpyxl`) | `xlsx`, `excel` | `read_only=True, data_only=True`, explicit `sheet_name` or active sheet, bounded cell/row/column limits |

### Registering decoders in `IngestionRuntime`

```python
from pyingestkit.application.decoders import DecoderRegistry
from pyingestkit.decoders import (
    CsvDecoder,
    DecoderLimits,
    ExcelDecoder,
    ExcelDecoderConfig,
    JsonDecoder,
    JsonDecoderConfig,
    JsonMode,
    ParquetDecoder,
    ParquetDecoderConfig,
)

decoders = DecoderRegistry()
decoders.register(CsvDecoder())
decoders.register(JsonDecoder(JsonDecoderConfig(mode=JsonMode.NDJSON)))
decoders.register(
    ParquetDecoder(
        ParquetDecoderConfig(
            columns=("customer_id", "amount", "created_at"),
            limits=DecoderLimits(max_rows=500_000),
        )
    )
)
decoders.register(
    ExcelDecoder(
        ExcelDecoderConfig(
            sheet_name="Invoices",
            limits=DecoderLimits(max_rows=100_000, max_columns=100),
        )
    )
)
```

Optional SDKs (`pyarrow`, `openpyxl`) are imported dynamically only when `decode()` or `decode_batches()` runs, keeping the base wheel free of heavy dependencies.

---

## 2. Constant-Memory Chunked Streaming (`pyingestkit.ports.streaming`)

For large files where materializing all rows in RAM at once is undesirable, use the additive streaming protocols without breaking the frozen 2.0 contracts:

- `FileArtifactStore.open_stream(reference)` (`StreamingArtifactStore`) opens a durable in-root artifact as a binary stream.
- `VerifiedHashStream` wraps any binary stream, computes SHA-256 incrementally, and raises `ArtifactIntegrityError` at EOF if bytes were tampered with.
- `CsvDecoder.decode_batches()`, `JsonDecoder(JsonMode.NDJSON).decode_batches()`, and `ParquetDecoder.decode_batches()` yield bounded `RecordBatch` chunks.

```python
from pyingestkit.adapters.filesystem import FileArtifactStore
from pyingestkit.decoders import CsvDecoder

store = FileArtifactStore(root=".pyingest/artifacts")
decoder = CsvDecoder()

with store.open_stream(raw_reference) as stream:
    for batch in decoder.decode_batches(
        stream,
        expected_sha256=raw_reference.checksum,
        batch_size=10_000,
    ):
        print(f"Batch {batch.batch_index}: {len(batch.records)} rows")
```

If the final SHA-256 digest does not match `expected_sha256`, `ArtifactIntegrityError` is raised before the iterator completes, allowing downstream transactional loaders to roll back atomically.
