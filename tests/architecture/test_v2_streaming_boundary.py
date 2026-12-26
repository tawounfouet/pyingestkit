from __future__ import annotations

from ._imports import imported_roots, matches_prefix, python_files

FORBIDDEN_STREAMING_PORT_IMPORTS = {
    "boto3",
    "botocore",
    "httpx",
    "openpyxl",
    "psycopg",
    "pyarrow",
    "sqlalchemy",
    "pyingestkit.adapters",
    "pyingestkit.application",
    "pyingestkit.cli",
    "pyingestkit.core",
}


def test_streaming_ports_are_provider_neutral() -> None:
    violations: list[str] = []
    for path, modules in imported_roots(python_files("ports/streaming.py")).items():
        for module in modules:
            if matches_prefix(module, FORBIDDEN_STREAMING_PORT_IMPORTS):
                violations.append(f"{path}: {module}")
    assert not violations, "\n".join(violations)
