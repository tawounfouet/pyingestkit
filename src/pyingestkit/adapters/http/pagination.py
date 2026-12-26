"""Bounded composable HTTP pagination built on top of HttpSourceConnector."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from pyingestkit.adapters.http.source import HttpSourceConnector
from pyingestkit.domain.acquisition import (
    AcquisitionRequest,
    AcquisitionResult,
    AcquisitionStatus,
)
from pyingestkit.domain.resources import ResourceReference
from pyingestkit.domain.runtime import (
    Diagnostic,
    DiagnosticSeverity,
    FailureCategory,
    FailureEvidence,
    OutcomeUncertainty,
    Retryability,
)
from pyingestkit.domain.sources import SourceKind
from pyingestkit.ports.sources import (
    SourceConnectorCapability,
    SourceConnectorDescriptor,
)

_LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;[^,]*\brel\s*=\s*"?next"?', re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class HttpPaginationPolicy:
    """Explicit safety bounds for paginated HTTP acquisition."""

    max_pages: int = 100
    max_total_bytes: int = 256 * 1024 * 1024
    delay_between_pages_seconds: float = 0.0
    fail_on_truncation: bool = True

    def __post_init__(self) -> None:
        if (
            not isinstance(self.max_pages, int)
            or isinstance(self.max_pages, bool)
            or self.max_pages < 1
        ):
            raise ValueError("HttpPaginationPolicy max_pages must be an int >= 1.")
        if (
            not isinstance(self.max_total_bytes, int)
            or isinstance(self.max_total_bytes, bool)
            or self.max_total_bytes < 1
        ):
            raise ValueError("HttpPaginationPolicy max_total_bytes must be an int >= 1.")
        if (
            not isinstance(self.delay_between_pages_seconds, (int, float))
            or isinstance(self.delay_between_pages_seconds, bool)
            or self.delay_between_pages_seconds < 0
        ):
            raise ValueError("HttpPaginationPolicy delay_between_pages_seconds must be >= 0.")
        if not isinstance(self.fail_on_truncation, bool):
            raise TypeError("HttpPaginationPolicy fail_on_truncation must be bool.")


@runtime_checkable
class HttpPaginationStrategy(Protocol):
    """Determine the next page URL from the current page response, or None when done."""

    def next_request_url(
        self,
        *,
        current_url: str,
        page_index: int,
        response_headers: tuple[tuple[str, str], ...],
        response_body: bytes,
    ) -> str | None: ...


class LinkHeaderPagination:
    """RFC 8288 pagination following `Link: <url>; rel=\"next\"` headers."""

    def next_request_url(
        self,
        *,
        current_url: str,
        page_index: int,
        response_headers: tuple[tuple[str, str], ...],
        response_body: bytes,
    ) -> str | None:
        del page_index, response_body
        for name, value in response_headers:
            if name.lower() == "link":
                match = _LINK_NEXT_RE.search(value)
                if match is not None:
                    return str(urljoin(current_url, match.group(1).strip()))
        return None


@dataclass(frozen=True, slots=True)
class JsonCursorPagination:
    """Follow cursor tokens extracted from a JSON response path."""

    cursor_path: tuple[str, ...]
    query_param: str = "cursor"

    def __post_init__(self) -> None:
        if not isinstance(self.cursor_path, tuple) or not self.cursor_path:
            raise ValueError("JsonCursorPagination cursor_path must be a non-empty tuple.")
        if not isinstance(self.query_param, str) or not self.query_param.strip():
            raise ValueError("JsonCursorPagination query_param must be non-blank.")

    def next_request_url(
        self,
        *,
        current_url: str,
        page_index: int,
        response_headers: tuple[tuple[str, str], ...],
        response_body: bytes,
    ) -> str | None:
        del page_index, response_headers
        try:
            payload = json.loads(response_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        cursor = _dig_json(payload, self.cursor_path)
        if cursor is None or (isinstance(cursor, str) and not cursor.strip()):
            return None
        return _replace_query_params(current_url, {self.query_param: str(cursor)})


@dataclass(frozen=True, slots=True)
class OffsetLimitPagination:
    """Increment offset by page_size until fewer than page_size items are returned."""

    page_size: int = 100
    offset_param: str = "offset"
    limit_param: str = "limit"
    items_path: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.page_size, int)
            or isinstance(self.page_size, bool)
            or self.page_size < 1
        ):
            raise ValueError("OffsetLimitPagination page_size must be an int >= 1.")
        if not self.offset_param.strip() or not self.limit_param.strip():
            raise ValueError("OffsetLimitPagination parameter names must be non-blank.")

    def next_request_url(
        self,
        *,
        current_url: str,
        page_index: int,
        response_headers: tuple[tuple[str, str], ...],
        response_body: bytes,
    ) -> str | None:
        del response_headers
        try:
            payload = json.loads(response_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        items = _dig_json(payload, self.items_path) if self.items_path else payload
        if not isinstance(items, list) or len(items) < self.page_size:
            return None
        next_offset = (page_index + 1) * self.page_size
        return _replace_query_params(
            current_url,
            {self.offset_param: str(next_offset), self.limit_param: str(self.page_size)},
        )


class PaginatedHttpSourceConnector:
    """Acquire multi-page HTTP APIs by composing a hardened HttpSourceConnector."""

    def __init__(
        self,
        *,
        connector: HttpSourceConnector,
        strategy: HttpPaginationStrategy,
        pagination_policy: HttpPaginationPolicy | None = None,
        items_path: tuple[str, ...] = (),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(connector, HttpSourceConnector):
            raise TypeError("PaginatedHttpSourceConnector requires an HttpSourceConnector.")
        if not isinstance(strategy, HttpPaginationStrategy):
            raise TypeError(
                "PaginatedHttpSourceConnector strategy must implement HttpPaginationStrategy."
            )
        policy = pagination_policy or HttpPaginationPolicy()
        if not isinstance(policy, HttpPaginationPolicy):
            raise TypeError(
                "PaginatedHttpSourceConnector pagination_policy must be HttpPaginationPolicy."
            )
        self._connector = connector
        self._strategy = strategy
        self._policy = policy
        self._items_path = items_path
        self._sleep = sleep

    @property
    def descriptor(self) -> SourceConnectorDescriptor:
        return SourceConnectorDescriptor(
            id="pyingestkit.http.paginated",
            display_name="Paginated HTTP(S)",
            connector_version="1",
            supported_source_kinds=(SourceKind.HTTP,),
            capabilities=(SourceConnectorCapability.ACQUIRE,),
            optional_dependencies_available=self._connector.descriptor.optional_dependencies_available,
        )

    def acquire(self, request: AcquisitionRequest) -> AcquisitionResult:
        if not isinstance(request, AcquisitionRequest):
            raise TypeError("PaginatedHttpSourceConnector.acquire expects AcquisitionRequest.")
        if request.source.kind is not SourceKind.HTTP or request.source.locator is None:
            raise ValueError("PaginatedHttpSourceConnector requires an HTTP Source with locator.")

        current_url = request.source.locator
        seen_urls: set[str] = set()
        ndjson_lines: list[bytes] = []
        total_bytes = 0
        pages_fetched = 0
        last_resource: ResourceReference | None = None
        all_diagnostics: list[Diagnostic] = []

        while True:
            if current_url in seen_urls:
                return self._failed(
                    request,
                    code="acquisition.http.pagination_cycle",
                    category=FailureCategory.EXTERNAL_PROVIDER,
                    summary="HTTP pagination detected a repeated page URL cycle.",
                    diagnostics=tuple(all_diagnostics),
                )
            seen_urls.add(current_url)

            page_source = replace(request.source, locator=current_url)
            page_request = replace(request, source=page_source)
            page_result = self._connector.acquire(page_request)
            all_diagnostics.extend(page_result.diagnostics)
            if page_result.status is not AcquisitionStatus.SUCCEEDED:
                return page_result

            body = page_result.content or b""
            pages_fetched += 1
            last_resource = page_result.resource

            emitted = _extract_ndjson_lines(body, self._items_path)
            for line in emitted:
                total_bytes += len(line) + 1
                if total_bytes > self._policy.max_total_bytes:
                    return self._failed(
                        request,
                        code="acquisition.http.pagination_too_large",
                        category=FailureCategory.RESOURCE_EXHAUSTED,
                        summary=(
                            "Paginated HTTP acquisition exceeded max_total_bytes="
                            f"{self._policy.max_total_bytes}."
                        ),
                        diagnostics=tuple(all_diagnostics),
                    )
                ndjson_lines.append(line)

            response_headers = _extract_link_headers_from_metadata(page_result.source_metadata)
            next_url = self._strategy.next_request_url(
                current_url=current_url,
                page_index=pages_fetched - 1,
                response_headers=response_headers,
                response_body=body,
            )
            if next_url is None:
                break

            if pages_fetched >= self._policy.max_pages:
                if self._policy.fail_on_truncation:
                    return self._failed(
                        request,
                        code="acquisition.http.pagination_limit_exceeded",
                        category=FailureCategory.RESOURCE_EXHAUSTED,
                        summary=(
                            "Paginated HTTP acquisition reached max_pages="
                            f"{self._policy.max_pages} with more pages remaining."
                        ),
                        diagnostics=tuple(all_diagnostics),
                    )
                break

            if self._policy.delay_between_pages_seconds > 0:
                self._sleep(self._policy.delay_between_pages_seconds)
            current_url = next_url

        combined = b"\n".join(ndjson_lines) + (b"\n" if ndjson_lines else b"")
        checksum = hashlib.sha256(combined).hexdigest()
        locator = (
            last_resource.locator
            if last_resource is not None and last_resource.locator is not None
            else request.source.locator
        )
        resource = ResourceReference(
            namespace="pyingestkit.resource.http.paginated",
            resource_id=hashlib.sha256(f"{locator}:{pages_fetched}".encode()).hexdigest(),
            locator=locator,
            media_type="application/x-ndjson",
            format="jsonl",
            metadata=(
                ("pages_fetched", str(pages_fetched)),
                ("record_lines", str(len(ndjson_lines))),
            ),
        )
        summary_diag = Diagnostic(
            code="acquisition.http.paginated.succeeded",
            severity=DiagnosticSeverity.INFO,
            summary="Paginated HTTP acquisition completed.",
            stage="acquire",
            source_context="http.paginated",
            details=(
                ("pages_fetched", str(pages_fetched)),
                ("size_bytes", str(len(combined))),
            ),
            ingestion_run_id=request.ingestion_run_id,
            correlation_id=request.correlation.correlation_id,
        )
        return AcquisitionResult(
            status=AcquisitionStatus.SUCCEEDED,
            ingestion_run_id=request.ingestion_run_id,
            correlation=request.correlation,
            source_kind=SourceKind.HTTP,
            resource=resource,
            content=combined,
            checksum_algorithm="sha256",
            checksum=checksum,
            size_bytes=len(combined),
            media_type="application/x-ndjson",
            source_metadata=(
                ("pages_fetched", str(pages_fetched)),
                ("record_lines", str(len(ndjson_lines))),
            ),
            diagnostics=tuple(all_diagnostics) + (summary_diag,),
        )

    @staticmethod
    def _failed(
        request: AcquisitionRequest,
        *,
        code: str,
        category: FailureCategory,
        summary: str,
        diagnostics: tuple[Diagnostic, ...],
    ) -> AcquisitionResult:
        failure = FailureEvidence(
            error_code=code,
            category=category,
            retryability=Retryability.NON_RETRYABLE,
            uncertainty=OutcomeUncertainty.KNOWN,
            ingestion_run_id=request.ingestion_run_id,
            correlation_id=request.correlation.correlation_id,
            source_component="PaginatedHttpSourceConnector",
            message_summary=summary,
        )
        return AcquisitionResult(
            status=AcquisitionStatus.FAILED,
            ingestion_run_id=request.ingestion_run_id,
            correlation=request.correlation,
            source_kind=SourceKind.HTTP,
            failure=failure,
            diagnostics=diagnostics,
        )


def _dig_json(payload: Any, path: tuple[str, ...]) -> Any:
    current = payload
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _replace_query_params(url: str, updates: dict[str, str]) -> str:
    parsed = urlsplit(url)
    params = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k not in updates
    ]
    for key, value in updates.items():
        params.append((key, value))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), ""))


def _extract_ndjson_lines(body: bytes, items_path: tuple[str, ...]) -> list[bytes]:
    if not body.strip():
        return []
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [body.strip()]
    target = _dig_json(parsed, items_path) if items_path else parsed
    if isinstance(target, list):
        return [
            json.dumps(item, separators=(",", ":"), sort_keys=True).encode("utf-8")
            for item in target
        ]
    if target is None:
        return []
    return [json.dumps(target, separators=(",", ":"), sort_keys=True).encode("utf-8")]


def _extract_link_headers_from_metadata(
    metadata: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str], ...]:
    return tuple((k, v) for k, v in metadata if k.lower() == "link")
