"""Unit tests for S3ClientPolicy and botocore Config translation (LOT-39)."""

from __future__ import annotations

import importlib.util

import pytest

from pyingestkit.adapters.s3 import S3ClientPolicy


def test_s3_client_policy_translates_to_botocore_config() -> None:
    policy = S3ClientPolicy(
        connect_timeout_seconds=5.0,
        read_timeout_seconds=45.0,
        max_pool_connections=20,
        max_attempts=4,
        retry_mode="adaptive",
        multipart_threshold_bytes=32 * 1024 * 1024,
        multipart_chunk_bytes=8 * 1024 * 1024,
    )
    kwargs = policy.to_botocore_kwargs()
    assert kwargs["connect_timeout"] == 5.0
    assert kwargs["read_timeout"] == 45.0
    assert kwargs["max_pool_connections"] == 20
    assert kwargs["retries"] == {"max_attempts": 4, "mode": "adaptive"}

    if importlib.util.find_spec("botocore") is not None:
        config = policy.to_botocore_config()
        assert config.connect_timeout == 5.0
        assert config.read_timeout == 45.0
        assert config.max_pool_connections == 20
        assert config.retries == {"max_attempts": 4, "mode": "adaptive"}


def test_s3_client_policy_validation() -> None:
    with pytest.raises(ValueError, match="connect_timeout_seconds"):
        S3ClientPolicy(connect_timeout_seconds=0)
    with pytest.raises(ValueError, match="read_timeout_seconds"):
        S3ClientPolicy(read_timeout_seconds=-1)
    with pytest.raises(ValueError, match="max_pool_connections"):
        S3ClientPolicy(max_pool_connections=0)
    with pytest.raises(ValueError, match="max_attempts"):
        S3ClientPolicy(max_attempts=0)
    with pytest.raises(ValueError, match="retry_mode"):
        S3ClientPolicy(retry_mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="multipart_threshold_bytes"):
        S3ClientPolicy(multipart_threshold_bytes=1024)
    with pytest.raises(ValueError, match="multipart_chunk_bytes"):
        S3ClientPolicy(multipart_chunk_bytes=1024)
