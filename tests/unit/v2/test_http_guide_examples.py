"""The HTTP guide only shows code that runs."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pyingestkit.adapters.http import HttpRequestV2, HttpResponseV2
from pyingestkit.adapters.http._httpx import HttpxHttpClientV2
from pyingestkit.domain.acquisition import AcquisitionStatus

_GUIDE = Path(__file__).parents[3] / "docs/guides/http-acquisition-and-ssrf-hardening.md"


def test_http_guide_examples_run_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    def send(_client: HttpxHttpClientV2, request: HttpRequestV2) -> HttpResponseV2:
        return HttpResponseV2(200, request.url, (("Content-Type", "text/csv"),), b"id\n1\n")

    monkeypatch.setattr(HttpxHttpClientV2, "send", send)
    for name in ("PARTNER_API_TOKEN", "PARTNER_CLIENT_SECRET", "PARTNER_REFRESH_TOKEN"):
        monkeypatch.setenv(name, "demo")
    blocks = re.findall(r"```python\n(.*?)```", _GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    namespace: dict[str, object] = {"__name__": "http_guide"}

    for number, block in enumerate(blocks, start=1):
        exec(compile(block, f"{_GUIDE.name} block {number}", "exec"), namespace)

    assert len(blocks) == 8
    assert namespace["result"].status is AcquisitionStatus.SUCCEEDED  # type: ignore[attr-defined]
