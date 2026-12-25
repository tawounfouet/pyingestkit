"""Concurrency and idempotence guarantees of PostgresTargetV2 on a real server."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

import pyingestkit.adapters.postgres.target as target_module
from pyingestkit.adapters.postgres import PostgresTargetV2
from pyingestkit.datasets import DatasetVersionReference, dataset_content_fingerprint
from pyingestkit.domain.decoding import DecodedRecord, DecodedRepresentation
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.domain.targets import (
    TargetLoadModeV2,
    TargetLoadRequestV2,
    TargetLoadResultV2,
    TargetLoadStatusV2,
)

POSTGRES_DSN = os.getenv("PYINGEST_TEST_POSTGRES_DSN") or ""

pytestmark = pytest.mark.skipif(
    not POSTGRES_DSN,
    reason="PYINGEST_TEST_POSTGRES_DSN is required for PostgreSQL concurrency E2E",
)

SUCCEEDED = TargetLoadStatusV2.SUCCEEDED
OVERWRITING_MODES = (
    TargetLoadModeV2.REPLACE,
    TargetLoadModeV2.TRUNCATE_LOAD,
    TargetLoadModeV2.UPSERT,
    TargetLoadModeV2.MERGE,
)


@pytest.fixture
def engine() -> Iterator[Engine]:
    value = create_engine(POSTGRES_DSN)
    yield value
    value.dispose()


@pytest.fixture
def schema(engine: Engine) -> Iterator[str]:
    """An empty schema per test, hence an audit table that does not exist yet."""
    name = f"pik_{uuid4().hex[:12]}"
    with engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {name}"))
    yield name
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA {name} CASCADE"))


def _create(engine: Engine, schema: str, table: str, *, key: bool = False) -> None:
    constraint = "PRIMARY KEY" if key else "NOT NULL"
    with engine.begin() as connection:
        connection.execute(
            text(f"CREATE TABLE {schema}.{table} (id varchar {constraint}, a varchar, b varchar)")
        )


def _rows(engine: Engine, schema: str, table: str) -> list[tuple[str, ...]]:
    with engine.connect() as connection:
        result = connection.execute(text(f"SELECT id, a, b FROM {schema}.{table} ORDER BY id, a"))
        return [tuple(row) for row in result]


def _request(
    schema: str,
    table: str,
    value: str,
    *,
    mode: TargetLoadModeV2 = TargetLoadModeV2.APPEND,
    dataset_id: str = "demo.dataset",
    rows: int = 1,
    update_columns: tuple[str, ...] = (),
    idempotent: bool = True,
) -> TargetLoadRequestV2:
    run_id = IngestionRunId.new()
    representation = DecodedRepresentation(
        records=tuple(
            DecodedRecord(fields=(("id", str(index)), ("a", value), ("b", value)))
            for index in range(rows)
        )
    )
    keyed = mode in (TargetLoadModeV2.UPSERT, TargetLoadModeV2.MERGE)
    return TargetLoadRequestV2(
        target_id="warehouse",
        ingestion_run_id=run_id,
        correlation=CorrelationContext(ingestion_run_id=str(run_id)),
        dataset_version=DatasetVersionReference(
            dataset_id=dataset_id,
            version_id=dataset_content_fingerprint(representation),
        ),
        representation=representation,
        table=table,
        schema=schema,
        mode=mode,
        key_columns=("id",) if keyed else (),
        update_columns=update_columns,
        idempotent=idempotent,
    )


def _load(request: TargetLoadRequestV2, dsn: str | None = None) -> TargetLoadResultV2:
    target = PostgresTargetV2(target_id="warehouse", dsn=dsn or POSTGRES_DSN)
    try:
        return target.load(request)
    finally:
        target.close()


def _load_together(
    requests: list[TargetLoadRequestV2], dsn: str | None = None
) -> list[TargetLoadResultV2]:
    barrier = threading.Barrier(len(requests))
    results: list[TargetLoadResultV2] = []

    def run(request: TargetLoadRequestV2) -> None:
        barrier.wait(timeout=10)
        results.append(_load(request, dsn))

    threads = [threading.Thread(target=run, args=(request,)) for request in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert len(results) == len(requests)
    return results


def _codes(results: list[TargetLoadResultV2]) -> list[str]:
    return sorted(result.diagnostics[0].code for result in results)


def test_parallel_loads_to_different_tables_all_succeed(engine: Engine, schema: str) -> None:
    for attempt in range(5):
        tables = [f"t_{attempt}_{index}" for index in range(4)]
        for table in tables:
            _create(engine, schema, table)
        results = _load_together([_request(schema, table, "x", rows=2000) for table in tables])
        assert [result.status for result in results] == [SUCCEEDED] * 4


@pytest.mark.parametrize("isolation", ["read committed", "repeatable read"])
def test_identical_concurrent_appends_write_once(
    engine: Engine, schema: str, isolation: str
) -> None:
    option = isolation.replace(" ", "%5C%20")
    separator = "&" if "?" in POSTGRES_DSN else "?"
    dsn = f"{POSTGRES_DSN}{separator}options=-c%20default_transaction_isolation%3D{option}"
    for attempt in range(10):
        table = f"t_{attempt}"
        _create(engine, schema, table)
        results = _load_together([_request(schema, table, "x") for _ in range(3)], dsn)
        assert [result.status for result in results] == [SUCCEEDED] * 3
        assert _codes(results) == [
            "target.postgres.skipped_idempotent",
            "target.postgres.skipped_idempotent",
            "target.postgres.succeeded",
        ]
        assert len(_rows(engine, schema, table)) == 1


def test_non_idempotent_concurrent_appends_are_all_written(engine: Engine, schema: str) -> None:
    _create(engine, schema, "t")
    results = _load_together([_request(schema, "t", "x", idempotent=False) for _ in range(3)])
    assert [result.status for result in results] == [SUCCEEDED] * 3
    assert len(_rows(engine, schema, "t")) == 3


@pytest.mark.parametrize("mode", OVERWRITING_MODES)
def test_returning_to_an_earlier_version_is_applied(
    engine: Engine, schema: str, mode: TargetLoadModeV2
) -> None:
    _create(engine, schema, "t", key=True)
    for value in ("A", "B", "A"):
        result = _load(_request(schema, "t", value, mode=mode))
        assert result.status is SUCCEEDED
        assert _codes([result]) == ["target.postgres.succeeded"]
        assert _rows(engine, schema, "t") == [("0", value, value)]

    repeated = _load(_request(schema, "t", "A", mode=mode))
    assert _codes([repeated]) == ["target.postgres.skipped_idempotent"]


def test_latest_load_is_known_despite_clock_skew(
    engine: Engine, schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timedelta

    real_datetime = datetime
    offset = timedelta(hours=1)

    class SkewedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[no-untyped-def]
            return real_datetime.now(tz) + offset

    monkeypatch.setattr(target_module, "datetime", SkewedDatetime)
    _create(engine, schema, "t", key=True)
    mode = TargetLoadModeV2.REPLACE
    _load(_request(schema, "t", "A", mode=mode))
    offset = timedelta(0)
    _load(_request(schema, "t", "B", mode=mode))
    _load(_request(schema, "t", "A", mode=mode))
    assert _rows(engine, schema, "t") == [("0", "A", "A")]


def test_datasets_with_identical_content_are_both_appended(engine: Engine, schema: str) -> None:
    _create(engine, schema, "t")
    for dataset_id in ("demo.one", "demo.two"):
        result = _load(_request(schema, "t", "x", dataset_id=dataset_id))
        assert _codes([result]) == ["target.postgres.succeeded"]
    assert len(_rows(engine, schema, "t")) == 2


@pytest.mark.parametrize("mode", [TargetLoadModeV2.UPSERT, TargetLoadModeV2.MERGE])
def test_changing_update_columns_is_not_a_duplicate(
    engine: Engine, schema: str, mode: TargetLoadModeV2
) -> None:
    _create(engine, schema, "t", key=True)
    _load(_request(schema, "t", "old", mode=mode))
    _load(_request(schema, "t", "new", mode=mode, update_columns=("a",)))
    assert _rows(engine, schema, "t") == [("0", "new", "old")]
    _load(_request(schema, "t", "new", mode=mode, update_columns=("b",)))
    assert _rows(engine, schema, "t") == [("0", "new", "new")]


def test_unreadable_evidence_blocks_the_write(engine: Engine, schema: str) -> None:
    _create(engine, schema, "t")
    assert _load(_request(schema, "t", "x")).status is SUCCEEDED
    with engine.begin() as connection:
        connection.execute(
            text(f"ALTER TABLE {schema}._pyingest_target_loads RENAME COLUMN status TO state")
        )

    result = _load(_request(schema, "t", "x"))

    assert result.status is TargetLoadStatusV2.ROLLED_BACK
    assert result.failure is not None
    assert result.failure.error_code == "target.postgres.admission_unavailable"
    assert len(_rows(engine, schema, "t")) == 1


def test_audit_table_from_2_2_0_is_upgraded_and_still_honoured(engine: Engine, schema: str) -> None:
    _create(engine, schema, "t")
    assert _load(_request(schema, "t", "x")).status is SUCCEEDED
    with engine.begin() as connection:
        connection.execute(
            text(
                f"ALTER TABLE {schema}._pyingest_target_loads "
                "DROP COLUMN reconciliation_fingerprint"
            )
        )

    results = _load_together([_request(schema, "t", "x") for _ in range(3)])

    assert _codes(results) == ["target.postgres.skipped_idempotent"] * 3
    assert len(_rows(engine, schema, "t")) == 1
