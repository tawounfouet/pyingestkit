"""V2 RFC-001 lifecycle governance commands for the `pik` CLI (`pik governance`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.table import Table

from pyingestkit.cli.common import fail
from pyingestkit.cli.console import console
from pyingestkit.cli.exit_codes import ExitCode
from pyingestkit.domain.governance import (
    ConditionalPublicationStatus,
    PublicationIntent,
    PublicationOperationId,
    PublicationRevision,
    RetentionPolicy,
    VersionHold,
)
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.governance.gc import GarbageCollectionPlanGuard
from pyingestkit.governance.retention import RetentionPlanner, RetentionStateLoader
from pyingestkit.governance.rollback import GovernedRollbackService

governance_app = typer.Typer(
    name="governance",
    help="Inspect and operate PyIngestKit V2 RFC-001 publication governance.",
    no_args_is_help=True,
)

_PUBLICATION_EXIT_CODES = {
    ConditionalPublicationStatus.SUCCEEDED: ExitCode.SUCCESS,
    ConditionalPublicationStatus.CONFLICT: ExitCode.PUBLICATION_CONFLICT,
    ConditionalPublicationStatus.FAILED: ExitCode.EXECUTION_FAILURE,
    ConditionalPublicationStatus.UNKNOWN_OUTCOME: ExitCode.PUBLICATION_UNCERTAIN,
}


def _open_ledger(dsn: str | None) -> Any:
    if not dsn or not dsn.strip():
        fail(
            "Ledger DSN is required via --ledger-dsn or PIK_LEDGER_DSN.",
            code=ExitCode.VALIDATION_ERROR,
        )
    from pyingestkit.adapters.postgres import PostgresPublicationLedger

    try:
        return PostgresPublicationLedger(dsn=dsn, auto_create_schema=False)
    except RuntimeError as exc:
        if "requires the 'postgres' extra" in str(exc):
            fail(str(exc), code=ExitCode.MISSING_OPTIONAL_DEPENDENCY)
        fail(str(exc), code=ExitCode.EXECUTION_FAILURE)


@governance_app.command("ops")
def ops_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """List registered publication operations for one dataset."""
    ledger = _open_ledger(ledger_dsn)
    try:
        operations = ledger.list_operations(dataset_id)
    finally:
        ledger.close()

    items = [
        {
            "operation_id": str(op.operation_id),
            "dataset_id": op.dataset_id,
            "version_id": op.dataset_version.version_id,
            "expected_revision": (
                op.expected_revision.value if op.expected_revision is not None else None
            ),
            "requested_at": op.requested_at.isoformat(),
        }
        for op in operations
    ]
    if as_json:
        typer.echo(json.dumps({"dataset_id": dataset_id, "operations": items}, indent=2))
        return

    table = Table(title=f"Publication Operations ({dataset_id})")
    table.add_column("Operation ID")
    table.add_column("Version ID")
    table.add_column("Expected Revision")
    table.add_column("Requested At")
    for item in items:
        table.add_row(
            str(item["operation_id"]),
            str(item["version_id"]),
            str(item["expected_revision"] or "None"),
            str(item["requested_at"]),
        )
    console.print(table)


@governance_app.command("unresolved")
def unresolved_command(
    dataset_id: Annotated[
        str | None,
        typer.Option("--dataset", help="Optional dataset filter."),
    ] = None,
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """List unresolved publication operations requiring reconciliation."""
    ledger = _open_ledger(ledger_dsn)
    try:
        unresolved = ledger.list_unresolved(dataset_id)
    finally:
        ledger.close()

    items = [
        {
            "operation_id": str(op.operation_id),
            "dataset_id": op.dataset_id,
            "version_id": op.dataset_version.version_id,
            "requested_at": op.requested_at.isoformat(),
        }
        for op in unresolved
    ]
    if as_json:
        typer.echo(json.dumps({"unresolved_count": len(items), "operations": items}, indent=2))
    else:
        if not items:
            console.print("[green]No unresolved publication operations.[/green]")
        else:
            table = Table(title="Unresolved Publication Operations")
            table.add_column("Operation ID")
            table.add_column("Dataset")
            table.add_column("Version ID")
            table.add_column("Requested At")
            for item in items:
                table.add_row(
                    item["operation_id"],
                    item["dataset_id"],
                    item["version_id"],
                    item["requested_at"],
                )
            console.print(table)

    if items:
        raise typer.Exit(code=int(ExitCode.PUBLICATION_UNCERTAIN))


@governance_app.command("holds")
def holds_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """List active VersionHold records protecting dataset versions from GC."""
    ledger = _open_ledger(ledger_dsn)
    try:
        holds = ledger.list_active_holds(dataset_id)
    finally:
        ledger.close()

    items = [
        {
            "dataset_id": hold.dataset_version.dataset_id,
            "version_id": hold.dataset_version.version_id,
            "held_at": hold.held_at.isoformat(),
            "reason": hold.reason,
        }
        for hold in holds
    ]
    if as_json:
        typer.echo(json.dumps({"dataset_id": dataset_id, "holds": items}, indent=2))
        return

    table = Table(title=f"Active Version Holds ({dataset_id})")
    table.add_column("Version ID")
    table.add_column("Held At")
    table.add_column("Reason")
    for item in items:
        table.add_row(
            str(item["version_id"]),
            str(item["held_at"]),
            str(item["reason"] or ""),
        )
    console.print(table)


@governance_app.command("hold-add")
def hold_add_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    version_id: Annotated[str, typer.Option("--version", help="Immutable version ID to hold.")],
    store_root: Annotated[
        Path,
        typer.Option("--store-root", help="Filesystem DatasetVersionStore root directory."),
    ],
    reason: Annotated[str, typer.Option("--reason", help="Operational reason for the hold.")],
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Place an explicit VersionHold protecting a stored version from GC."""
    from pyingestkit.adapters.filesystem import FileDatasetVersionStore

    store = FileDatasetVersionStore(root=store_root)
    try:
        reference = store.get(dataset_id, version_id)
    except (KeyError, ValueError, OSError) as exc:
        fail(f"Unable to locate version {version_id!r}: {exc}", code=ExitCode.VALIDATION_ERROR)

    hold = VersionHold(
        dataset_version=reference,
        held_at=datetime.now(UTC),
        reason=reason,
    )
    ledger = _open_ledger(ledger_dsn)
    try:
        placed = ledger.place_hold(hold)
    finally:
        ledger.close()

    payload = {
        "status": "held",
        "dataset_id": placed.dataset_version.dataset_id,
        "version_id": placed.dataset_version.version_id,
        "held_at": placed.held_at.isoformat(),
        "reason": placed.reason,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    console.print(f"[green]Placed hold[/green] on {dataset_id}@{version_id}")


@governance_app.command("hold-release")
def hold_release_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    version_id: Annotated[str, typer.Option("--version", help="Immutable version ID.")],
    store_root: Annotated[
        Path,
        typer.Option("--store-root", help="Filesystem DatasetVersionStore root directory."),
    ],
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Release an active VersionHold for a dataset version."""
    from pyingestkit.adapters.filesystem import FileDatasetVersionStore

    store = FileDatasetVersionStore(root=store_root)
    try:
        reference = store.get(dataset_id, version_id)
    except (KeyError, ValueError, OSError) as exc:
        fail(f"Unable to locate version {version_id!r}: {exc}", code=ExitCode.VALIDATION_ERROR)

    ledger = _open_ledger(ledger_dsn)
    try:
        released = ledger.release_hold(reference, released_at=datetime.now(UTC))
    finally:
        ledger.close()

    payload = {
        "released": released,
        "dataset_id": dataset_id,
        "version_id": version_id,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    if released:
        console.print(f"[green]Released hold[/green] on {dataset_id}@{version_id}")
    else:
        console.print(f"[yellow]No active hold found[/yellow] for {dataset_id}@{version_id}")


@governance_app.command("rollback")
def rollback_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    version_id: Annotated[
        str,
        typer.Option("--version", help="Existing immutable DatasetVersion ID to publish."),
    ],
    store_root: Annotated[
        Path,
        typer.Option("--store-root", help="Filesystem DatasetVersionStore root directory."),
    ],
    expected_revision: Annotated[
        str | None,
        typer.Option(
            "--expected-revision",
            help="Expected current CAS revision (omit to inspect current snapshot).",
        ),
    ] = None,
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Execute a governed CAS rollback to an existing immutable DatasetVersion."""
    from pyingestkit.adapters.filesystem import (
        FileConditionalDatasetPublisher,
        FileDatasetVersionStore,
    )

    store = FileDatasetVersionStore(root=store_root)
    try:
        reference = store.get(dataset_id, version_id)
    except (KeyError, ValueError, OSError) as exc:
        fail(f"Rollback target not found: {exc}", code=ExitCode.VALIDATION_ERROR)

    ledger = _open_ledger(ledger_dsn)
    try:
        publisher = FileConditionalDatasetPublisher(store=store, ledger=ledger)
        if expected_revision is not None:
            resolved_revision = PublicationRevision(expected_revision)
        else:
            resolved_revision = publisher.inspect(dataset_id).revision

        run_id = IngestionRunId.new()
        intent = PublicationIntent(
            operation_id=PublicationOperationId.new(),
            dataset_version=reference,
            ingestion_run_id=run_id,
            correlation=CorrelationContext(ingestion_run_id=str(run_id)),
            expected_revision=resolved_revision,
            requested_at=datetime.now(UTC),
        )
        service = GovernedRollbackService(store=store, publisher=publisher, ledger=ledger)
        outcome = service.rollback(intent)
    finally:
        ledger.close()

    payload = {
        "operation_id": str(outcome.intent.operation_id),
        "dataset_id": dataset_id,
        "target_version_id": version_id,
        "status": outcome.status.value,
        "revision": (
            outcome.snapshot.revision.value
            if outcome.snapshot and outcome.snapshot.revision
            else None
        ),
        "error": outcome.failure.error_code if outcome.failure else None,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
    else:
        console.print(
            f"[bold]Rollback {dataset_id} -> {version_id}:[/bold] "
            f"{outcome.status.value} (revision: {payload['revision']})"
        )
    raise typer.Exit(code=int(_PUBLICATION_EXIT_CODES[outcome.status]))


@governance_app.command("gc")
def gc_command(
    dataset_id: Annotated[str, typer.Option("--dataset", help="Logical dataset identifier.")],
    store_root: Annotated[
        Path,
        typer.Option("--store-root", help="Filesystem DatasetVersionStore root directory."),
    ],
    keep_last: Annotated[int, typer.Option("--keep-last", min=1)] = 1,
    min_age_seconds: Annotated[int | None, typer.Option("--min-age-seconds", min=0)] = None,
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Delete eligible candidates. Without --apply, runs in dry-run plan-only mode.",
        ),
    ] = False,
    ledger_dsn: Annotated[
        str | None,
        typer.Option(
            "--ledger-dsn",
            envvar="PIK_LEDGER_DSN",
            help="PostgreSQL lifecycle ledger DSN (prefer PIK_LEDGER_DSN).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit JSON output.")] = False,
) -> None:
    """Plan (and optionally apply) guarded RFC-001 garbage collection."""
    from pyingestkit.adapters.filesystem import (
        FileConditionalDatasetPublisher,
        FileDatasetVersionGarbageCollector,
        FileDatasetVersionStore,
    )

    policy = RetentionPolicy(keep_last=keep_last, min_age_seconds=min_age_seconds)
    store = FileDatasetVersionStore(root=store_root)
    ledger = _open_ledger(ledger_dsn)
    try:
        publisher = FileConditionalDatasetPublisher(store=store, ledger=ledger)
        loader = RetentionStateLoader(
            store=store,
            publisher=publisher,
            ledger=ledger,
            holds=ledger,
        )
        state = loader.capture(dataset_id)
        now = datetime.now(UTC)
        plan = RetentionPlanner.plan(state, policy=policy, created_at=now)

        deletions: list[dict[str, str | None]] = []
        if apply and plan.candidate_versions:
            guard = GarbageCollectionPlanGuard(plan=plan, state_loader=loader)
            gc = FileDatasetVersionGarbageCollector(store=store, ledger=ledger, guard=guard)
            for candidate in plan.candidate_versions:
                result = gc.delete(
                    candidate,
                    plan_id=plan.plan_id,
                    expected_evidence=plan.evidence_fingerprint,
                    requested_at=datetime.now(UTC),
                )
                deletions.append(
                    {
                        "version_id": candidate.version_id,
                        "status": result.status.value,
                        "error": result.failure.error_code if result.failure else None,
                    }
                )
    finally:
        ledger.close()

    payload = {
        "plan_id": str(plan.plan_id),
        "dataset_id": dataset_id,
        "mode": "apply" if apply else "plan_only",
        "protected_versions": [ref.version_id for ref in plan.protected_versions],
        "candidate_versions": [ref.version_id for ref in plan.candidate_versions],
        "deletions": deletions,
    }
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return

    console.print(
        f"[bold]GC Plan {plan.plan_id}[/bold] ({payload['mode']}): "
        f"{len(plan.protected_versions)} protected, {len(plan.candidate_versions)} candidates"
    )
    if apply:
        for item in deletions:
            console.print(f"  - {item['version_id']}: {item['status']}")
