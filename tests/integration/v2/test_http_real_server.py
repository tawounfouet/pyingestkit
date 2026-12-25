"""HTTP acquisition against real sockets: default client, retries, redirects, evidence."""

from __future__ import annotations

import json
import logging
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import trustme

from pyingestkit.adapters.filesystem import FileArtifactStore, FileDatasetVersionStore
from pyingestkit.adapters.http import (
    AntiSsrfValidator,
    ClientCredentialsOAuthProvider,
    HttpAccessPolicy,
    HttpCredentialResolverV2,
    HttpSourceConnector,
    OAuthTokenManager,
)
from pyingestkit.application.decoders import DecoderRegistry
from pyingestkit.application.sources import SourceRegistry
from pyingestkit.decoders import CsvDecoder
from pyingestkit.domain.acquisition import (
    AcquisitionRequest,
    AcquisitionResult,
    AcquisitionStatus,
)
from pyingestkit.domain.ingestion import IngestionDefinition
from pyingestkit.domain.resources import CredentialReference
from pyingestkit.domain.runtime import CorrelationContext, OutcomeUncertainty, Retryability
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.domain.sources import Source
from pyingestkit.runtime.v2 import IngestionRuntime

_CSV = b"id,name\n1,Ada\n"
_HOST = "api.example.test"
_OTHER_HOST = "files.example.test"


@dataclass(frozen=True)
class _Received:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class _Reply:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = _CSV
    delay: float = 0.0


@dataclass
class _Server:
    port: int
    received: list[_Received]
    server_names: list[str | None]


_Handler = Callable[[_Received], _Reply]
_StartServer = Callable[..., _Server]


class _LoopbackValidator(AntiSsrfValidator):
    """Resolve every test hostname to the local server, which the real policy forbids."""

    def resolve_and_validate(self, host: str, port: int = 443) -> tuple[str, ...]:
        return ("127.0.0.1",)


@pytest.fixture
def start_server() -> Iterator[_StartServer]:
    running: list[tuple[ThreadingHTTPServer, threading.Thread]] = []

    def start(
        handler: _Handler = lambda _request: _Reply(),
        *,
        certificate: trustme.LeafCert | None = None,
    ) -> _Server:
        received: list[_Received] = []
        server_names: list[str | None] = []

        class RequestHandler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                request = _Received(
                    self.command,
                    self.path,
                    {name.lower(): value for name, value in self.headers.items()},
                    self.rfile.read(size),
                )
                received.append(request)
                reply = handler(request)
                time.sleep(reply.delay)
                try:
                    self.send_response(reply.status)
                    for name, value in reply.headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(reply.body)))
                    self.end_headers()
                    self.wfile.write(reply.body)
                except OSError:
                    pass  # The client gave up first, which is what the timeout test does.

            do_GET = do_POST = do_PUT = _serve

            def log_message(self, format: str, *args: object) -> None:
                pass

        class Server(ThreadingHTTPServer):
            def handle_error(self, request: object, client_address: object) -> None:
                pass  # A refused TLS handshake is reported by the client side.

        server = Server(("127.0.0.1", 0), RequestHandler)
        if certificate is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            certificate.configure_cert(context)

            def record_name(_socket: object, name: str | None, _context: object) -> None:
                server_names.append(name)

            context.sni_callback = record_name
            server.socket = context.wrap_socket(
                server.socket, server_side=True, do_handshake_on_connect=False
            )
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        running.append((server, thread))
        return _Server(server.server_port, received, server_names)

    yield start

    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _policy(*servers: _Server, **overrides: object) -> HttpAccessPolicy:
    values: dict[str, object] = {
        "allowed_hosts": (_HOST, _OTHER_HOST),
        "allowed_ports": tuple(server.port for server in servers),
        "allow_http": True,
        "timeout_seconds": 5.0,
        "retry_backoff_seconds": 0.0,
    }
    values.update(overrides)
    return HttpAccessPolicy(**values)  # type: ignore[arg-type]


def _connector(policy: HttpAccessPolicy, **options: object) -> HttpSourceConnector:
    return HttpSourceConnector(
        policy=policy,
        validator=_LoopbackValidator(),
        **options,  # type: ignore[arg-type]
    )


def _acquire(
    connector: HttpSourceConnector,
    url: str,
    *,
    credential: bool = False,
    **metadata: str,
) -> AcquisitionResult:
    run_id = IngestionRunId.new()
    return connector.acquire(
        AcquisitionRequest(
            source=Source.http(
                url=url,
                credential=CredentialReference("demo", provider="test") if credential else None,
                metadata=tuple(metadata.items()),
            ),
            ingestion_run_id=run_id,
            correlation=CorrelationContext(ingestion_run_id=str(run_id)),
        )
    )


def _bearer() -> HttpCredentialResolverV2:
    return HttpCredentialResolverV2(
        lambda _reference: {"Authorization": "Bearer wire-secret", "X-Api-Key": "key-secret"}
    )


# --- Default client -----------------------------------------------------------------------


def test_default_client_reads_a_plain_http_server(start_server: _StartServer) -> None:
    server = start_server()

    result = _acquire(_connector(_policy(server)), f"http://{_HOST}:{server.port}/data.csv")

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert result.content == _CSV
    assert server.received[0].headers["host"] == f"{_HOST}:{server.port}"


def test_default_client_verifies_tls_against_the_original_hostname(
    start_server: _StartServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    authority = trustme.CA()
    authority.cert_pem.write_to_path(tmp_path / "ca.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    server = start_server(certificate=authority.issue_cert(_HOST))

    result = _acquire(_connector(_policy(server)), f"https://{_HOST}:{server.port}/data.csv")

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert result.content == _CSV
    assert server.server_names == [_HOST]


@pytest.mark.parametrize("trusted, name", [(True, _OTHER_HOST), (False, _HOST)])
def test_default_client_refuses_a_certificate_it_cannot_verify(
    start_server: _StartServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    trusted: bool,
    name: str,
) -> None:
    authority = trustme.CA()
    known = authority if trusted else trustme.CA()
    known.cert_pem.write_to_path(tmp_path / "ca.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    server = start_server(certificate=authority.issue_cert(name))

    result = _acquire(
        _connector(_policy(server, max_attempts=1)), f"https://{_HOST}:{server.port}/data.csv"
    )

    assert result.failure is not None
    assert result.failure.error_code == "acquisition.http.transport"
    assert server.server_names == [_HOST]
    assert server.received == []


def test_default_client_tries_the_next_validated_address(start_server: _StartServer) -> None:
    server = start_server()

    class TwoAddresses(AntiSsrfValidator):
        def resolve_and_validate(self, host: str, port: int = 443) -> tuple[str, ...]:
            return ("127.0.0.2", "127.0.0.1")  # Nothing listens on the first one.

    connector = HttpSourceConnector(
        policy=_policy(server, max_attempts=1), validator=TwoAddresses()
    )

    result = _acquire(connector, f"http://{_HOST}:{server.port}/data.csv")

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure


# --- Retries ------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_write_is_sent_once_after_a_timeout(start_server: _StartServer, method: str) -> None:
    server = start_server(lambda _request: _Reply(delay=0.6))

    result = _acquire(
        _connector(_policy(server, timeout_seconds=0.2)),
        f"http://{_HOST}:{server.port}/orders",
        http_method=method,
        http_payload='{"id": 1}',
    )

    assert [request.method for request in server.received] == [method]
    assert result.failure is not None
    assert result.failure.error_code == "acquisition.http.timeout"
    assert result.failure.uncertainty is OutcomeUncertainty.REQUIRES_RECONCILIATION
    assert result.failure.retryability is Retryability.RETRYABLE_AFTER_RECONCILIATION


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_write_is_sent_once_after_a_server_error(start_server: _StartServer, method: str) -> None:
    server = start_server(lambda _request: _Reply(status=500))

    result = _acquire(
        _connector(_policy(server)),
        f"http://{_HOST}:{server.port}/orders",
        http_method=method,
        http_payload='{"id": 1}',
    )

    assert [request.method for request in server.received] == [method]
    assert result.failure is not None
    assert result.failure.error_code == "acquisition.http.status_500"
    assert result.failure.uncertainty is OutcomeUncertainty.REQUIRES_RECONCILIATION
    assert result.failure.retryability is Retryability.RETRYABLE_AFTER_RECONCILIATION


def test_rate_limited_write_is_sent_once_with_a_known_outcome(start_server: _StartServer) -> None:
    server = start_server(lambda _request: _Reply(status=429))

    result = _acquire(
        _connector(_policy(server)), f"http://{_HOST}:{server.port}/orders", http_method="POST"
    )

    assert len(server.received) == 1
    assert result.failure is not None
    assert result.failure.uncertainty is OutcomeUncertainty.KNOWN
    assert result.failure.retryability is Retryability.RETRYABLE


def test_write_declared_idempotent_is_retried(start_server: _StartServer) -> None:
    server = start_server(
        lambda _request: _Reply(status=503 if len(server.received) < 3 else 200),
    )

    result = _acquire(
        _connector(_policy(server)),
        f"http://{_HOST}:{server.port}/search",
        http_method="POST",
        http_payload='{"status": "active"}',
        http_idempotent="true",
    )

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert [request.body for request in server.received] == [b'{"status": "active"}'] * 3


def test_read_is_still_retried(start_server: _StartServer) -> None:
    server = start_server(lambda _request: _Reply(status=503 if len(server.received) < 3 else 200))

    result = _acquire(_connector(_policy(server)), f"http://{_HOST}:{server.port}/data.csv")

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert len(server.received) == 3


# --- Redirects ----------------------------------------------------------------------------


def _redirect(status: int, location: str) -> _Handler:
    return lambda _request: _Reply(status=status, headers={"Location": location}, body=b"")


def test_credentials_stay_on_a_same_origin_redirect(start_server: _StartServer) -> None:
    def handler(request: _Received) -> _Reply:
        if request.path == "/start":
            return _Reply(302, {"Location": "/data.csv"}, b"")
        return _Reply()

    server = start_server(handler)

    result = _acquire(
        _connector(_policy(server), credential_resolver=_bearer()),
        f"http://{_HOST}:{server.port}/start",
        credential=True,
    )

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert server.received[1].headers["authorization"] == "Bearer wire-secret"


@pytest.mark.parametrize("other_host", [_OTHER_HOST, _HOST])
def test_credentials_do_not_follow_a_redirect_to_another_origin(
    start_server: _StartServer, other_host: str
) -> None:
    second = start_server()
    first = start_server(_redirect(302, f"http://{other_host}:{second.port}/data.csv"))

    result = _acquire(
        _connector(_policy(first, second), credential_resolver=_bearer()),
        f"http://{_HOST}:{first.port}/start",
        credential=True,
    )

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert first.received[0].headers["authorization"] == "Bearer wire-secret"
    assert "authorization" not in second.received[0].headers
    assert "x-api-key" not in second.received[0].headers


def test_oauth_token_is_not_renewed_for_another_origin(start_server: _StartServer) -> None:
    second = start_server(lambda _request: _Reply(status=401))

    def handler(request: _Received) -> _Reply:
        if request.path == "/token":
            return _Reply(body=json.dumps({"access_token": "wire-secret"}).encode())
        return _Reply(302, {"Location": f"http://{_OTHER_HOST}:{second.port}/data.csv"}, b"")

    first = start_server(handler)
    manager = OAuthTokenManager(
        ClientCredentialsOAuthProvider(f"http://{_HOST}:{first.port}/token", "id", "secret")
    )

    result = _acquire(
        _connector(_policy(first, second), oauth_manager=manager),
        f"http://{_HOST}:{first.port}/start",
        credential=True,
    )

    assert result.failure is not None
    assert result.failure.error_code == "acquisition.http.status_401"
    assert ["authorization" in request.headers for request in second.received] == [False]
    assert [request.path for request in first.received] == ["/token", "/start"]


@pytest.mark.parametrize("method, status", [("POST", 303), ("PUT", 303), ("POST", 302)])
def test_redirect_after_a_write_is_read_without_the_body(
    start_server: _StartServer, method: str, status: int
) -> None:
    second = start_server()
    first = start_server(_redirect(status, f"http://{_OTHER_HOST}:{second.port}/data.csv"))

    result = _acquire(
        _connector(_policy(first, second)),
        f"http://{_HOST}:{first.port}/orders",
        http_method=method,
        http_payload="body-secret",
    )

    assert result.status is AcquisitionStatus.SUCCEEDED, result.failure
    assert [(r.method, r.body) for r in second.received] == [("GET", b"")]


@pytest.mark.parametrize("status", [307, 308])
def test_body_is_not_replayed_to_another_origin(start_server: _StartServer, status: int) -> None:
    second = start_server()
    first = start_server(_redirect(status, f"http://{_OTHER_HOST}:{second.port}/orders"))

    result = _acquire(
        _connector(_policy(first, second)),
        f"http://{_HOST}:{first.port}/orders",
        http_method="POST",
        http_payload="body-secret",
    )

    assert result.failure is not None
    assert result.failure.error_code == "acquisition.http.redirect_forbidden"
    assert second.received == []


def test_failed_read_after_a_redirected_write_still_needs_reconciliation(
    start_server: _StartServer,
) -> None:
    def handler(request: _Received) -> _Reply:
        if request.method == "POST":
            return _Reply(303, {"Location": "/orders/1"}, b"")
        return _Reply(status=500)

    server = start_server(handler)

    result = _acquire(
        _connector(_policy(server)), f"http://{_HOST}:{server.port}/orders", http_method="POST"
    )

    assert [request.method for request in server.received] == ["POST", "GET", "GET", "GET"]
    assert result.failure is not None
    assert result.failure.retryability is Retryability.RETRYABLE_AFTER_RECONCILIATION


# --- Evidence -----------------------------------------------------------------------------


def test_query_secrets_never_reach_the_stores_or_the_logs(
    start_server: _StartServer, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secrets = {
        "client_secret": "MARK-client",
        "refresh_token": "MARK-refresh",
        "key": "MARK-key",
        "code": "MARK-code",
        "X-Goog-Signature": "MARK-goog",
        "anything_else": "MARK-other",
    }
    query = "&".join(f"{name}={value}" for name, value in secrets.items())

    def handler(request: _Received) -> _Reply:
        if request.path.startswith("/start"):
            return _Reply(302, {"Location": f"/customers.csv?page=2&{query}"}, b"")
        return _Reply(headers={"Content-Type": "text/csv"})

    server = start_server(handler)
    connector = _connector(_policy(server))
    start_url = f"http://{_HOST}:{server.port}/start?key=MARK-start"
    sources = SourceRegistry()
    sources.register(connector)
    decoders = DecoderRegistry()
    decoders.register(CsvDecoder())
    runtime = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=tmp_path / "artifacts"),
        versions=FileDatasetVersionStore(root=tmp_path / "versions"),
    )

    with caplog.at_level(logging.INFO):
        acquired = _acquire(connector, start_url)
        result = runtime.execute(
            IngestionDefinition(
                name="demo.http_secrets",
                source=Source.http(url=start_url),
                decoder="csv",
                dataset="demo.http_secrets",
            )
        )

    assert result.succeeded, result
    assert "MARK-client" in server.received[1].path  # The server still gets the full query.
    stored = [path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()]
    assert stored
    assert not any(b"MARK" in content for content in stored)
    assert "MARK" not in repr(result)
    assert acquired.resource is not None
    assert acquired.resource.locator == f"http://{_HOST}:{server.port}/customers.csv?page=2"
    assert "MARK" not in repr(acquired)
    assert "MARK" not in caplog.text
