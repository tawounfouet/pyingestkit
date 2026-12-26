from __future__ import annotations

from ._imports import imported_roots, matches_prefix, python_files

FORBIDDEN_OBSERVABILITY_IMPORTS = {
    "boto3",
    "botocore",
    "httpx",
    "opentelemetry",
    "psycopg",
    "pyarrow",
    "requests",
    "sqlalchemy",
    "pyingestkit.adapters",
    "pyingestkit.application",
    "pyingestkit.cli",
    "pyingestkit.core",
}


def test_observability_layer_is_provider_and_sdk_neutral() -> None:
    violations: list[str] = []
    for path, modules in imported_roots(python_files("observability")).items():
        for module in modules:
            if matches_prefix(module, FORBIDDEN_OBSERVABILITY_IMPORTS):
                violations.append(f"{path}: {module}")
    assert not violations, "\n".join(violations)
