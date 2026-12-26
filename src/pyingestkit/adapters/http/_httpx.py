"""HTTPX-backed implementation of the V2 HTTP transport port with SSRF hardening."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Any, Self

import httpcore
import httpx

from pyingestkit.adapters.http._ssrf import AntiSsrfValidator, SsrfSecurityError
from pyingestkit.adapters.http.transport import (
    HttpRequestV2,
    HttpResponseTooLargeErrorV2,
    HttpResponseV2,
    HttpTimeoutErrorV2,
    HttpTransportErrorV2,
)


class SsrfSafeNetworkBackend(httpcore.NetworkBackend):
    """NetworkBackend that validates destinations against SSRF rules before TCP connect."""

    def __init__(self, validator: AntiSsrfValidator) -> None:
        self._validator = validator
        self._real_backend = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        *alternatives, last_ip = self._validator.resolve_and_validate(host, port)
        for target_ip in alternatives:
            try:
                return self._connect(target_ip, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                continue  # Same host, next validated address (for example IPv6, then IPv4).
        return self._connect(last_ip, port, timeout, local_address, socket_options)

    def _connect(
        self,
        ip: str,
        port: int,
        timeout: float | None,
        local_address: str | None,
        socket_options: Iterable[Any] | None,
    ) -> httpcore.NetworkStream:
        return self._real_backend.connect_tcp(
            ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        raise SsrfSecurityError("UNIX domain socket connections are forbidden by SSRF policy.")

    def sleep(self, seconds: float) -> None:
        self._real_backend.sleep(seconds)


_HTTPCORE_TRANSPORT_ERRORS = (
    httpcore.NetworkError,
    httpcore.ProtocolError,
    httpcore.ProxyError,
    httpcore.UnsupportedProtocol,
)


class _HttpcoreResponseStream(httpx.SyncByteStream):
    """Bridge an httpcore.Response stream to httpx.SyncByteStream without private hooks."""

    def __init__(self, core_response: httpcore.Response) -> None:
        self._core_response = core_response

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield from self._core_response.iter_stream()
        except httpcore.TimeoutException as exc:
            raise httpx.ReadTimeout(str(exc)) from exc
        except _HTTPCORE_TRANSPORT_ERRORS as exc:
            raise httpx.ReadError(str(exc)) from exc

    def close(self) -> None:
        self._core_response.close()


class SsrfSafeHttpTransport(httpx.BaseTransport):
    """Public httpx.BaseTransport wrapping httpcore with SSRF-validated networking."""

    def __init__(
        self,
        validator: AntiSsrfValidator | None = None,
        *,
        proxy_url: str | None = None,
    ) -> None:
        effective_validator = validator or AntiSsrfValidator()
        backend = SsrfSafeNetworkBackend(effective_validator)
        # The TLS context comes from HTTPX, so SSL_CERT_FILE and SSL_CERT_DIR are honoured.
        ssl_context = httpx.create_ssl_context()
        if proxy_url is not None:
            self._pool: httpcore.ConnectionPool | httpcore.HTTPProxy = httpcore.HTTPProxy(
                proxy_url=proxy_url,
                ssl_context=ssl_context,
                network_backend=backend,
            )
        else:
            self._pool = httpcore.ConnectionPool(
                ssl_context=ssl_context,
                network_backend=backend,
            )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            core_response = self._pool.handle_request(core_request)
        except SsrfSecurityError:
            raise
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc)) from exc
        except httpcore.ProxyError as exc:
            raise httpx.ProxyError(str(exc)) from exc
        except _HTTPCORE_TRANSPORT_ERRORS as exc:
            raise httpx.TransportError(str(exc)) from exc

        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            stream=_HttpcoreResponseStream(core_response),
            extensions=core_response.extensions,
        )

    def close(self) -> None:
        self._pool.close()


def create_ssrf_safe_transport(
    validator: AntiSsrfValidator | None = None,
    *,
    proxy_url: str | None = None,
) -> SsrfSafeHttpTransport:
    """Create an HTTPX transport with SSRF protection and DNS rebinding immunity."""
    return SsrfSafeHttpTransport(validator=validator, proxy_url=proxy_url)


class HttpxHttpClientV2:
    """Synchronous HTTPX adapter with bounded response-body reads and SSRF hardening."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        validator: AntiSsrfValidator | None = None,
        proxy_url: str | None = None,
    ) -> None:
        self._transport: SsrfSafeHttpTransport | None = None
        if client is not None:
            self._client = client
        else:
            self._transport = create_ssrf_safe_transport(validator, proxy_url=proxy_url)
            self._client = httpx.Client(transport=self._transport)

    @contextmanager
    def _exchange(self, request: HttpRequestV2) -> Iterator[httpx.Response]:
        native_request = self._client.build_request(
            request.method,
            request.url,
            content=request.body if request.body else None,
            headers=dict(request.headers),
            timeout=request.timeout_seconds,
        )
        if self._transport is None:
            response = self._client.send(native_request, stream=True, follow_redirects=False)
        else:
            # httpx.Client logs every URL at INFO level, query secrets included. Calling the
            # transport directly keeps them out of the application logs.
            response = self._transport.handle_request(native_request)
            response.request = native_request
            self._client.cookies.extract_cookies(response)
        try:
            yield response
        finally:
            response.close()

    def send(self, request: HttpRequestV2) -> HttpResponseV2:
        try:
            with self._exchange(request) as response:
                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        declared_size = int(content_length)
                    except ValueError:
                        declared_size = None
                    if declared_size is not None and declared_size > request.max_bytes:
                        raise HttpResponseTooLargeErrorV2(
                            "HTTP response Content-Length exceeds the configured acquisition limit."
                        )

                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > request.max_bytes:
                        raise HttpResponseTooLargeErrorV2(
                            "HTTP response body exceeds the configured acquisition limit."
                        )

                return HttpResponseV2(
                    status_code=response.status_code,
                    url=str(response.url),
                    headers=tuple((key, value) for key, value in response.headers.items()),
                    content=bytes(body),
                )
        except HttpResponseTooLargeErrorV2:
            raise
        except SsrfSecurityError:
            raise
        except httpx.TimeoutException as exc:
            raise HttpTimeoutErrorV2("HTTP acquisition timed out.") from exc
        except httpx.HTTPError as exc:
            raise HttpTransportErrorV2(f"HTTP transport failed with {type(exc).__name__}.") from exc

    def close(self) -> None:
        if self._transport is not None:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
