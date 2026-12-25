"""Shared test configuration."""

from __future__ import annotations

import socket
from typing import Any

import pytest

_PUBLIC_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def _resolve_reserved_test_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve RFC 2606 names to a public address, so suites with a fake client run offline."""
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(host, str) and host.endswith((".test", ".example")):
            return real_getaddrinfo(_PUBLIC_IP, port, *args, **kwargs)
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
