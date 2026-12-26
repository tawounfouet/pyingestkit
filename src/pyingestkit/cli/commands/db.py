"""Database schema management commands for PyIngestKit V2 (`pik db`)."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from pyingestkit.cli.common import fail
from pyingestkit.cli.console import console
from pyingestkit.cli.exit_codes import ExitCode

db_app = typer.Typer(
    name="db",
    help="Provision and inspect PostgreSQL V2 schemas separately from runtime workloads.",
    no_args_is_help=True,
)


@db_app.command("render-ddl")
def render_ddl_command(
    component: Annotated[
        str,
        typer.Option(
            "--component",
            help="Schema component to render: all, ledger, or target.",
        ),
    ] = "all",
    schema: Annotated[
        str,
        typer.Option(
            "--schema",
            help="Target PostgreSQL schema for _pyingest_target_loads.",
        ),
    ] = "public",
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit rendered DDL statements as JSON."),
    ] = False,
) -> None:
    """Print idempotent PostgreSQL DDL statements without connecting to a database."""
    normalized = component.strip().lower()
    if normalized not in {"all", "ledger", "target"}:
        fail(
            f"Unsupported component {component!r}. Expected: all, ledger, or target.",
            code=ExitCode.VALIDATION_ERROR,
        )

    import re

    from pyingestkit.adapters.postgres._sql import (
        render_ledger_ddl_sql,
        render_target_audit_ddl_sql,
    )

    if not re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", schema) or len(schema.encode("utf-8")) > 63:
        fail(f"Invalid PostgreSQL schema identifier: {schema!r}.", code=ExitCode.VALIDATION_ERROR)

    sections: dict[str, str] = {}
    if normalized in {"all", "ledger"}:
        sections["ledger"] = render_ledger_ddl_sql()
    if normalized in {"all", "target"}:
        sections["target"] = render_target_audit_ddl_sql(schema=schema)

    if as_json:
        typer.echo(
            json.dumps({"component": normalized, "schema": schema, "ddl": sections}, indent=2)
        )
        return

    for name, ddl in sections.items():
        typer.echo(f"-- PyIngestKit V2 DDL ({name})")
        typer.echo(ddl)
        typer.echo("")


@db_app.command("init-schema")
def init_schema_command(
    dsn: Annotated[
        str | None,
        typer.Option(
            "--dsn",
            envvar="PIK_POSTGRES_DSN",
            help="PostgreSQL DSN (prefer PIK_POSTGRES_DSN environment variable).",
        ),
    ] = None,
    component: Annotated[
        str,
        typer.Option(
            "--component",
            help="Schema component to initialize: all, ledger, or target.",
        ),
    ] = "all",
    schema: Annotated[
        str,
        typer.Option(
            "--schema",
            help="Target PostgreSQL schema for _pyingest_target_loads.",
        ),
    ] = "public",
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output."),
    ] = False,
) -> None:
    """Explicitly create or upgrade PostgreSQL V2 lifecycle/audit tables (DBA/migration step)."""
    if not dsn or not dsn.strip():
        fail(
            "PostgreSQL DSN is required via --dsn or PIK_POSTGRES_DSN.",
            code=ExitCode.VALIDATION_ERROR,
        )
    normalized = component.strip().lower()
    if normalized not in {"all", "ledger", "target"}:
        fail(
            f"Unsupported component {component!r}. Expected: all, ledger, or target.",
            code=ExitCode.VALIDATION_ERROR,
        )

    from pyingestkit.adapters.postgres import (
        PostgresPublicationLedger,
        PostgresTargetV2,
    )

    initialized: list[str] = []
    safe_dsn = ""
    try:
        if normalized in {"all", "ledger"}:
            ledger = PostgresPublicationLedger(dsn=dsn, auto_create_schema=False)
            safe_dsn = ledger.safe_dsn
            try:
                ledger.ensure_schema()
                initialized.append("ledger")
            finally:
                ledger.close()
        if normalized in {"all", "target"}:
            target = PostgresTargetV2(
                target_id="pik-db-init",
                dsn=dsn,
                default_schema=schema,
                auto_create_schema=False,
            )
            safe_dsn = safe_dsn or target.safe_dsn
            try:
                target.ensure_schema(schema=schema)
                initialized.append("target")
            finally:
                target.close()
    except (RuntimeError, ValueError, Exception) as exc:  # noqa: BLE001
        message = str(exc)
        if "requires the 'postgres' extra" in message:
            fail(message, code=ExitCode.MISSING_OPTIONAL_DEPENDENCY)
        fail(f"Schema initialization failed: {message}", code=ExitCode.EXECUTION_FAILURE)

    payload = {
        "status": "ok",
        "dsn": safe_dsn,
        "schema": schema,
        "initialized": initialized,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    console.print(
        f"[bold green]Initialized PostgreSQL V2 schema[/bold green] ({', '.join(initialized)}) "
        f"at {safe_dsn}"
    )
