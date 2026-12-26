"""Additive streaming ports for bounded-memory V2 batch processing (LOT-41)."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterator
from dataclasses import dataclass
from typing import BinaryIO, Protocol, runtime_checkable

from pyingestkit.domain.artifacts import ArtifactIntegrityError, ArtifactReference
from pyingestkit.domain.decoding.models import DecodedRecord, SchemaEvidence


@dataclass(frozen=True, slots=True)
class RecordBatch:
    """One bounded chunk of decoded records yielded by a StreamingDecoder."""

    batch_index: int
    records: tuple[DecodedRecord, ...]
    schema: SchemaEvidence

    def __post_init__(self) -> None:
        if not isinstance(self.batch_index, int) or self.batch_index < 0:
            raise ValueError("RecordBatch batch_index must be an int >= 0.")
        if not isinstance(self.records, tuple):
            raise TypeError("RecordBatch records must be a tuple of DecodedRecord.")
        if not isinstance(self.schema, SchemaEvidence):
            raise TypeError("RecordBatch schema must be SchemaEvidence.")


class VerifiedHashStream(io.BufferedIOBase):
    """Binary stream wrapper that verifies SHA-256 incrementally and fails on EOF mismatch."""

    def __init__(self, stream: BinaryIO, *, expected_sha256: str) -> None:
        self._stream = stream
        self._expected_sha256 = expected_sha256.lower()
        self._hasher = hashlib.sha256()
        self._bytes_read = 0
        self._verified = False

    @property
    def bytes_read(self) -> int:
        return self._bytes_read

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def read(self, size: int | None = -1) -> bytes:
        chunk = self._stream.read(-1 if size is None else size)
        if chunk:
            self._hasher.update(chunk)
            self._bytes_read += len(chunk)
        else:
            self.verify()
        return chunk

    def read1(self, size: int = -1) -> bytes:
        return self.read(size)

    def readline(self, size: int | None = -1) -> bytes:
        line = self._stream.readline(-1 if size is None else size)
        if line:
            self._hasher.update(line)
            self._bytes_read += len(line)
        else:
            self.verify()
        return line

    def verify(self) -> None:
        """Verify accumulated SHA-256 digest against expected_sha256."""
        if self._verified:
            return
        actual = self._hasher.hexdigest()
        if actual != self._expected_sha256:
            raise ArtifactIntegrityError(
                "Streamed artifact SHA-256 mismatch: bytes do not match reference evidence."
            )
        self._verified = True


@runtime_checkable
class StreamingArtifactStore(Protocol):
    """Additive stream-oriented artifact persistence keeping 2.0 ArtifactStore intact."""

    def open_stream(self, reference: ArtifactReference) -> BinaryIO: ...


@runtime_checkable
class StreamingDecoder(Protocol):
    """Additive chunked decoder protocol for constant-memory processing."""

    def decode_batches(
        self,
        stream: BinaryIO,
        *,
        expected_sha256: str,
        batch_size: int = 10_000,
    ) -> Iterator[RecordBatch]: ...
