"""Connection pool and timeout policies for PostgreSQL V2 adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


@dataclass(frozen=True, slots=True)
class PostgresConnectionPolicy:
    """Explicit pool and timeout limits for PostgreSQL V2 adapters."""

    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout_seconds: float = 30.0
    pool_recycle_seconds: int = 1800
    connect_timeout_seconds: int = 10
    statement_timeout_ms: int | None = None
    lock_timeout_ms: int | None = None
    application_name: str = "pyingestkit"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.pool_size, int)
            or isinstance(self.pool_size, bool)
            or self.pool_size < 1
        ):
            raise ValueError("PostgresConnectionPolicy pool_size must be an int >= 1.")
        if (
            not isinstance(self.max_overflow, int)
            or isinstance(self.max_overflow, bool)
            or self.max_overflow < 0
        ):
            raise ValueError("PostgresConnectionPolicy max_overflow must be an int >= 0.")
        if (
            not isinstance(self.pool_timeout_seconds, (int, float))
            or isinstance(self.pool_timeout_seconds, bool)
            or self.pool_timeout_seconds <= 0
        ):
            raise ValueError("PostgresConnectionPolicy pool_timeout_seconds must be > 0.")
        if (
            not isinstance(self.pool_recycle_seconds, int)
            or isinstance(self.pool_recycle_seconds, bool)
            or self.pool_recycle_seconds < -1
        ):
            raise ValueError("PostgresConnectionPolicy pool_recycle_seconds must be >= -1.")
        if (
            not isinstance(self.connect_timeout_seconds, int)
            or isinstance(self.connect_timeout_seconds, bool)
            or self.connect_timeout_seconds < 1
        ):
            raise ValueError(
                "PostgresConnectionPolicy connect_timeout_seconds must be an int >= 1."
            )
        if self.statement_timeout_ms is not None and (
            not isinstance(self.statement_timeout_ms, int)
            or isinstance(self.statement_timeout_ms, bool)
            or self.statement_timeout_ms < 1
        ):
            raise ValueError("PostgresConnectionPolicy statement_timeout_ms must be an int >= 1.")
        if self.lock_timeout_ms is not None and (
            not isinstance(self.lock_timeout_ms, int)
            or isinstance(self.lock_timeout_ms, bool)
            or self.lock_timeout_ms < 1
        ):
            raise ValueError("PostgresConnectionPolicy lock_timeout_ms must be an int >= 1.")
        if not isinstance(self.application_name, str) or not self.application_name.strip():
            raise ValueError("PostgresConnectionPolicy application_name must be non-blank.")
        if any(ch in self.application_name for ch in (" ", "\n", "\r", "\t", "'", '"', ";")):
            raise ValueError(
                "PostgresConnectionPolicy application_name must not contain spaces or SQL quotes."
            )

    def connect_args(self) -> dict[str, Any]:
        """Translate policy timeouts into psycopg3 connect_args."""
        args: dict[str, Any] = {
            "connect_timeout": self.connect_timeout_seconds,
            "application_name": self.application_name.strip(),
        }
        options: list[str] = []
        if self.statement_timeout_ms is not None:
            options.append(f"-c statement_timeout={self.statement_timeout_ms}")
        if self.lock_timeout_ms is not None:
            options.append(f"-c lock_timeout={self.lock_timeout_ms}")
        if options:
            args["options"] = " ".join(options)
        return args

    def engine_kwargs(self) -> dict[str, Any]:
        """Return keyword arguments suitable for sqlalchemy.create_engine()."""
        return {
            "future": True,
            "pool_pre_ping": True,
            "pool_size": self.pool_size,
            "max_overflow": self.max_overflow,
            "pool_timeout": float(self.pool_timeout_seconds),
            "pool_recycle": self.pool_recycle_seconds,
            "connect_args": self.connect_args(),
        }


def create_postgres_engine(
    normalized_dsn: str,
    policy: PostgresConnectionPolicy | None = None,
) -> Engine:
    """Create a bounded SQLAlchemy engine for PostgreSQL adapters."""
    if policy is None:
        return create_engine(
            normalized_dsn,
            future=True,
            pool_pre_ping=True,
        )
    return create_engine(normalized_dsn, **policy.engine_kwargs())
