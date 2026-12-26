"""Unit tests for composable bounded HTTP pagination (LOT-41)."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from pyingestkit.adapters.http import (
    HttpAccessPolicy,
    HttpPaginationPolicy,
    HttpRequestV2,
    HttpResponseV2,
    HttpSourceConnector,
    JsonCursorPagination,
    LinkHeaderPagination,
    OffsetLimitPagination,
    PaginatedHttpSourceConnector,
)
from pyingestkit.domain.acquisition import AcquisitionRequest, AcquisitionStatus
from pyingestkit.domain.runtime import CorrelationContext, FailureCategory
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.domain.sources import Source


class _MockClient:
    def __init__(self, handler: Callable[[HttpRequestV2], HttpResponseV2]) -> None:
        self._handler = handler

    def send(self, request: HttpRequestV2) -> HttpResponseV2:
        return self._handler(request)


def _request(url: str) -> AcquisitionRequest:
    run_id = IngestionRunId.new()
    return AcquisitionRequest(
        source=Source.http(url=url),
        ingestion_run_id=run_id,
        correlation=CorrelationContext(ingestion_run_id=str(run_id)),
    )


def _base_connector(handler: Callable[[HttpRequestV2], HttpResponseV2]) -> HttpSourceConnector:
    return HttpSourceConnector(
        policy=HttpAccessPolicy(
            allowed_hosts=("api.example.test",),
            retry_backoff_seconds=0.0,
            persisted_query_parameters=("page", "cursor", "offset", "limit"),
        ),
        client=_MockClient(handler),
    )


def test_link_header_pagination_collects_all_pages_into_ndjson() -> None:
    def handler(req: HttpRequestV2) -> HttpResponseV2:
        if "page=2" in req.url:
            return HttpResponseV2(
                200,
                req.url,
                (("Content-Type", "application/json"),),
                json.dumps([{"id": 3}]).encode(),
            )
        return HttpResponseV2(
            200,
            req.url,
            (
                ("Content-Type", "application/json"),
                ("Link", '<https://api.example.test/items?page=2>; rel="next"'),
            ),
            json.dumps([{"id": 1}, {"id": 2}]).encode(),
        )

    connector = PaginatedHttpSourceConnector(
        connector=_base_connector(handler),
        strategy=LinkHeaderPagination(),
    )
    res = connector.acquire(_request("https://api.example.test/items?page=1"))
    assert res.status is AcquisitionStatus.SUCCEEDED
    assert res.content is not None
    lines = [json.loads(line) for line in res.content.decode().splitlines()]
    assert lines == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert ("pages_fetched", "2") in res.source_metadata


def test_json_cursor_pagination_and_cycle_detection() -> None:
    def handler(req: HttpRequestV2) -> HttpResponseV2:
        if "cursor=c2" in req.url:
            return HttpResponseV2(
                200,
                req.url,
                (("Content-Type", "application/json"),),
                json.dumps({"data": [{"id": 2}], "meta": {"next": None}}).encode(),
            )
        return HttpResponseV2(
            200,
            req.url,
            (("Content-Type", "application/json"),),
            json.dumps({"data": [{"id": 1}], "meta": {"next": "c2"}}).encode(),
        )

    connector = PaginatedHttpSourceConnector(
        connector=_base_connector(handler),
        strategy=JsonCursorPagination(cursor_path=("meta", "next"), query_param="cursor"),
        items_path=("data",),
    )
    res = connector.acquire(_request("https://api.example.test/events"))
    assert res.status is AcquisitionStatus.SUCCEEDED
    assert res.content is not None
    assert [json.loads(line) for line in res.content.decode().splitlines()] == [
        {"id": 1},
        {"id": 2},
    ]

    # Cycle detection
    def cyclic_handler(req: HttpRequestV2) -> HttpResponseV2:
        return HttpResponseV2(
            200,
            req.url,
            (("Content-Type", "application/json"),),
            json.dumps({"data": [{"id": 1}], "meta": {"next": "same"}}).encode(),
        )

    cyclic = PaginatedHttpSourceConnector(
        connector=_base_connector(cyclic_handler),
        strategy=JsonCursorPagination(cursor_path=("meta", "next"), query_param="cursor"),
        items_path=("data",),
    )
    res_cycle = cyclic.acquire(_request("https://api.example.test/events?cursor=same"))
    assert res_cycle.status is AcquisitionStatus.FAILED
    assert res_cycle.failure is not None
    assert res_cycle.failure.error_code == "acquisition.http.pagination_cycle"


def test_offset_limit_pagination_and_truncation_guard() -> None:
    def handler(req: HttpRequestV2) -> HttpResponseV2:
        if "offset=2" in req.url:
            return HttpResponseV2(200, req.url, (), json.dumps([{"id": 3}, {"id": 4}]).encode())
        if "offset=4" in req.url:
            return HttpResponseV2(200, req.url, (), json.dumps([{"id": 5}]).encode())
        return HttpResponseV2(200, req.url, (), json.dumps([{"id": 1}, {"id": 2}]).encode())

    ok = PaginatedHttpSourceConnector(
        connector=_base_connector(handler),
        strategy=OffsetLimitPagination(page_size=2),
        pagination_policy=HttpPaginationPolicy(max_pages=5),
    ).acquire(_request("https://api.example.test/rows"))
    assert ok.status is AcquisitionStatus.SUCCEEDED
    assert ok.content is not None
    assert len(ok.content.decode().splitlines()) == 5

    truncated = PaginatedHttpSourceConnector(
        connector=_base_connector(handler),
        strategy=OffsetLimitPagination(page_size=2),
        pagination_policy=HttpPaginationPolicy(max_pages=2, fail_on_truncation=True),
    ).acquire(_request("https://api.example.test/rows"))
    assert truncated.status is AcquisitionStatus.FAILED
    assert truncated.failure is not None
    assert truncated.failure.error_code == "acquisition.http.pagination_limit_exceeded"
    assert truncated.failure.category is FailureCategory.RESOURCE_EXHAUSTED


def test_pagination_policy_validation() -> None:
    with pytest.raises(ValueError, match="max_pages"):
        HttpPaginationPolicy(max_pages=0)
    with pytest.raises(ValueError, match="max_total_bytes"):
        HttpPaginationPolicy(max_total_bytes=0)
