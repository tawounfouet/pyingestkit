"""Unit tests for PostgresConnectionPolicy and DDL separation (LOT-39)."""

from __future__ import annotations

import pytest

from pyingestkit.adapters.postgres import (
    PostgresConnectionPolicy,
    PostgresPublicationLedger,
    PostgresTargetV2,
)


def test_postgres_connection_policy_translates_timeouts_and_pool() -> None:
    policy = PostgresConnectionPolicy(
        pool_size=4,
        max_overflow=8,
        pool_timeout_seconds=15.0,
        pool_recycle_seconds=900,
        connect_timeout_seconds=5,
        statement_timeout_ms=30000,
        lock_timeout_ms=5000,
        application_name="seqens_ingest",
    )
    kwargs = policy.engine_kwargs()
    assert kwargs["pool_size"] == 4
    assert kwargs["max_overflow"] == 8
    assert kwargs["pool_timeout"] == 15.0
    assert kwargs["pool_recycle"] == 900
    assert kwargs["connect_args"]["connect_timeout"] == 5
    assert kwargs["connect_args"]["application_name"] == "seqens_ingest"
    assert "-c statement_timeout=30000" in kwargs["connect_args"]["options"]
    assert "-c lock_timeout=5000" in kwargs["connect_args"]["options"]


def test_postgres_connection_policy_omits_options_when_timeouts_none() -> None:
    policy = PostgresConnectionPolicy()
    assert "options" not in policy.connect_args()


def test_postgres_connection_policy_validation_errors() -> None:
    with pytest.raises(ValueError, match="pool_size"):
        PostgresConnectionPolicy(pool_size=0)
    with pytest.raises(ValueError, match="max_overflow"):
        PostgresConnectionPolicy(max_overflow=-1)
    with pytest.raises(ValueError, match="connect_timeout_seconds"):
        PostgresConnectionPolicy(connect_timeout_seconds=0)
    with pytest.raises(ValueError, match="statement_timeout_ms"):
        PostgresConnectionPolicy(statement_timeout_ms=0)
    with pytest.raises(ValueError, match="lock_timeout_ms"):
        PostgresConnectionPolicy(lock_timeout_ms=0)
    with pytest.raises(ValueError, match="application_name"):
        PostgresConnectionPolicy(application_name="bad;name")


def test_postgres_ddl_rendering_without_live_database() -> None:
    target_ddl = PostgresTargetV2.render_ddl_sql("analytics")
    assert 'CREATE TABLE IF NOT EXISTS "analytics"."_pyingest_target_loads"' in target_ddl
    assert "reconciliation_fingerprint VARCHAR(64)" in target_ddl
    assert "CREATE INDEX IF NOT EXISTS" in target_ddl

    ledger_ddl = PostgresPublicationLedger.render_ddl_sql()
    assert "pyingestkit_v2_publication_operation" in ledger_ddl
    assert "pyingestkit_v2_publication_event" in ledger_ddl
    assert "pyingestkit_v2_version_hold" in ledger_ddl
    assert "pyingestkit_v2_replay_lineage" in ledger_ddl


def test_postgres_target_accepts_policy_and_auto_create_schema_flag() -> None:
    policy = PostgresConnectionPolicy(pool_size=2, statement_timeout_ms=10000)
    target = PostgresTargetV2(
        target_id="warehouse",
        dsn="postgresql://user:secret@localhost:5432/db",
        connection_policy=policy,
        auto_create_schema=False,
    )
    assert target.connection_policy is policy
    assert target.auto_create_schema is False
