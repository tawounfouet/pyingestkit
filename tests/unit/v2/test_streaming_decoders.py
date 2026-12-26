"""Unit tests for additive streaming decoders and VerifiedHashStream (LOT-41)."""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pyingestkit.adapters.filesystem import FileArtifactStore
from pyingestkit.decoders import CsvDecoder, JsonDecoder, JsonDecoderConfig, JsonMode
from pyingestkit.domain.artifacts import (
    ArtifactIntegrityError,
    ArtifactKind,
    PutArtifactRequest,
)
from pyingestkit.domain.resources import ResourceReference
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.ports.streaming import StreamingArtifactStore, StreamingDecoder


def test_csv_decoder_decode_batches_verifies_sha256_and_chunks(tmp_path: Path) -> None:
    store = FileArtifactStore(root=tmp_path / "artifacts")
    assert isinstance(store, StreamingArtifactStore)

    decoder = CsvDecoder()
    assert isinstance(decoder, StreamingDecoder)

    content = b"id,name\n1,Ada\n2,Grace\n3,Linus\n4,Alan\n5,Barbara\n"
    sha = hashlib.sha256(content).hexdigest()
    run_id = IngestionRunId.new()
    put = store.put(
        PutArtifactRequest(
            ingestion_run_id=run_id,
            correlation=CorrelationContext(ingestion_run_id=str(run_id)),
            kind=ArtifactKind.RAW,
            name="people.csv",
            content=content,
            source_resource=ResourceReference("test", "people", "file:///people.csv"),
            source_acquired_at=datetime.now(UTC),
        )
    )
    assert put.reference is not None

    with store.open_stream(put.reference) as stream:
        batches = list(decoder.decode_batches(stream, expected_sha256=sha, batch_size=2))

    assert [b.batch_index for b in batches] == [0, 1, 2]
    assert [len(b.records) for b in batches] == [2, 2, 1]
    assert dict(batches[0].records[0].fields) == {"id": "1", "name": "Ada"}

    with store.open_stream(put.reference) as bad_stream:
        with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
            list(decoder.decode_batches(bad_stream, expected_sha256="0" * 64, batch_size=2))


def test_jsonl_decoder_decode_batches_chunks_and_verifies_sha256() -> None:
    decoder = JsonDecoder(JsonDecoderConfig(mode=JsonMode.NDJSON))
    assert isinstance(decoder, StreamingDecoder)

    content = b'{"id":1}\n{"id":2}\n{"id":3}\n'
    sha = hashlib.sha256(content).hexdigest()
    batches = list(decoder.decode_batches(io.BytesIO(content), expected_sha256=sha, batch_size=2))
    assert [len(b.records) for b in batches] == [2, 1]
    assert dict(batches[1].records[0].fields) == {"id": 3}

    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        list(decoder.decode_batches(io.BytesIO(content), expected_sha256="f" * 64, batch_size=2))
