"""PostgreSQL adapters for PyIngestKit V2."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pyingestkit.adapters.postgres._policy import PostgresConnectionPolicy
    from pyingestkit.adapters.postgres.publication_ledger import PostgresPublicationLedger
    from pyingestkit.adapters.postgres.target import PostgresTargetV2

__all__ = [
    "PostgresConnectionPolicy",
    "PostgresPublicationLedger",
    "PostgresTargetV2",
]


def __getattr__(name: str) -> Any:
    if name == "PostgresConnectionPolicy":
        from pyingestkit.adapters.postgres._policy import PostgresConnectionPolicy

        return PostgresConnectionPolicy
    if name == "PostgresPublicationLedger":
        from pyingestkit.adapters.postgres.publication_ledger import PostgresPublicationLedger

        return PostgresPublicationLedger
    if name == "PostgresTargetV2":
        from pyingestkit.adapters.postgres.target import PostgresTargetV2

        return PostgresTargetV2
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
