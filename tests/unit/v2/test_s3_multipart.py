"""Unit tests for S3 create-once multipart upload with abort-on-error (LOT-41)."""

from __future__ import annotations

from typing import Any

import pytest

from pyingestkit.adapters.s3._objects import (
    S3ClientPolicy,
    S3ObjectIOV2,
)


class _NotFoundError(Exception):
    def __init__(self, code: str = "404") -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class _FakeMultipartS3Client:
    def __init__(
        self,
        *,
        fail_on_part: int | None = None,
        conflict_on_complete: bool = False,
    ) -> None:
        self.objects: dict[str, bytes] = {}
        self.aborted: list[str] = []
        self.parts: dict[str, list[tuple[int, bytes]]] = {}
        self._fail_on_part = fail_on_part
        self._conflict_on_complete = conflict_on_complete

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise _NotFoundError("404")
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.objects[kwargs["Key"]] = kwargs["Body"]
        return {"ETag": '"single"'}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        raise NotImplementedError(Key)

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return {}

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket, Key
        return {}

    def create_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        upload_id = f"up-{kwargs['Key']}"
        self.parts[upload_id] = []
        return {"UploadId": upload_id}

    def upload_part(self, **kwargs: Any) -> dict[str, Any]:
        part_num = int(kwargs["PartNumber"])
        if self._fail_on_part == part_num:
            raise RuntimeError("transient network cut")
        self.parts[kwargs["UploadId"]].append((part_num, kwargs["Body"]))
        return {"ETag": f'"etag-{part_num}"'}

    def complete_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs.get("IfNoneMatch") == "*"
        if self._conflict_on_complete:
            raise _NotFoundError("412")
        upload_id = kwargs["UploadId"]
        assembled = b"".join(body for _, body in sorted(self.parts[upload_id]))
        self.objects[kwargs["Key"]] = assembled
        return {"ETag": '"multi"'}

    def abort_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        self.aborted.append(kwargs["UploadId"])
        return {}


def test_s3_multipart_create_once_assembles_all_parts() -> None:
    client = _FakeMultipartS3Client()
    policy = S3ClientPolicy(
        multipart_threshold_bytes=5 * 1024 * 1024,
        multipart_chunk_bytes=5 * 1024 * 1024,
    )
    io_layer = S3ObjectIOV2(bucket="lake", prefix="raw", client=client, client_policy=policy)
    payload = b"a" * (5 * 1024 * 1024) + b"b" * (1024 * 1024)

    created = io_layer.put_create_once("raw/big.bin", payload, kind="artifact-raw")
    assert created is True
    assert client.objects["raw/big.bin"] == payload
    assert len(client.parts["up-raw/big.bin"]) == 2
    assert client.aborted == []


def test_s3_multipart_aborts_on_part_failure_and_handles_412_conflict() -> None:
    failing_client = _FakeMultipartS3Client(fail_on_part=2)
    policy = S3ClientPolicy(
        multipart_threshold_bytes=5 * 1024 * 1024,
        multipart_chunk_bytes=5 * 1024 * 1024,
    )
    io_fail = S3ObjectIOV2(bucket="lake", prefix="raw", client=failing_client, client_policy=policy)
    payload = b"x" * (6 * 1024 * 1024)

    with pytest.raises(RuntimeError, match="multipart"):
        io_fail.put_create_once("raw/fail.bin", payload, kind="artifact-raw")
    assert failing_client.aborted == ["up-raw/fail.bin"]
    assert "raw/fail.bin" not in failing_client.objects

    conflict_client = _FakeMultipartS3Client(conflict_on_complete=True)
    io_conflict = S3ObjectIOV2(
        bucket="lake", prefix="raw", client=conflict_client, client_policy=policy
    )
    assert io_conflict.put_create_once("raw/race.bin", payload, kind="artifact-raw") is False
    assert conflict_client.aborted == ["up-raw/race.bin"]
