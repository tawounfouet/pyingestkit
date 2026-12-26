"""Unit tests for V2 CLI commands `pik governance` and `pik db` (LOT-40)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pyingestkit import IngestionDefinition, IngestionRuntime, Source
from pyingestkit.adapters.filesystem import (
    FileAccessPolicy,
    FileArtifactStore,
    FileConditionalDatasetPublisher,
    FileDatasetVersionStore,
    FileSourceConnector,
)
from pyingestkit.adapters.memory import MemoryPublicationLedger
from pyingestkit.application.decoders import DecoderRegistry
from pyingestkit.application.sources import SourceRegistry
from pyingestkit.cli.app import app
from pyingestkit.cli.commands import governance as governance_cli
from pyingestkit.cli.exit_codes import ExitCode
from pyingestkit.decoders import CsvDecoder
from pyingestkit.domain.governance import (
    PublicationIntent,
    PublicationOperationId,
    PublicationRevision,
)
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId

runner = CliRunner()


class _ClosableMemoryLedger(MemoryPublicationLedger):
    def close(self) -> None:
        return None


def _seed_versions(tmp_path: Path) -> tuple[Path, _ClosableMemoryLedger, str, str, str]:
    store_root = tmp_path / "datasets"
    artifacts_root = tmp_path / "artifacts"
    ledger = _ClosableMemoryLedger()

    sources = SourceRegistry()
    sources.register(FileSourceConnector(policy=FileAccessPolicy(allowed_roots=(tmp_path,))))
    decoders = DecoderRegistry()
    decoders.register(CsvDecoder())
    store = FileDatasetVersionStore(root=store_root)
    publisher = FileConditionalDatasetPublisher(store=store, ledger=ledger)

    csv_path = tmp_path / "customers.csv"
    t1 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)
    t3 = t2 + timedelta(hours=1)

    csv_path.write_text("id,name\n1,Ada\n", encoding="utf-8")
    r1 = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=artifacts_root),
        versions=store,
        clock=lambda: t1,
    ).run(
        IngestionDefinition(
            name="customers",
            source=Source.file(path=str(csv_path)),
            decoder="csv",
            dataset="customers",
        )
    )
    assert r1.succeeded and r1.dataset_version is not None
    v1 = r1.dataset_version

    pub1 = publisher.compare_and_publish(
        PublicationIntent(
            operation_id=PublicationOperationId.new(),
            dataset_version=v1,
            ingestion_run_id=r1.run.ingestion_run_id,
            correlation=r1.run.correlation,
            expected_revision=PublicationRevision.initial(),
            requested_at=t1,
        )
    )
    assert pub1.snapshot is not None

    csv_path.write_text("id,name\n1,Ada\n2,Grace\n", encoding="utf-8")
    r2 = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=artifacts_root),
        versions=store,
        clock=lambda: t2,
    ).run(
        IngestionDefinition(
            name="customers",
            source=Source.file(path=str(csv_path)),
            decoder="csv",
            dataset="customers",
        )
    )
    assert r2.succeeded and r2.dataset_version is not None
    v2 = r2.dataset_version

    pub2 = publisher.compare_and_publish(
        PublicationIntent(
            operation_id=PublicationOperationId.new(),
            dataset_version=v2,
            ingestion_run_id=r2.run.ingestion_run_id,
            correlation=r2.run.correlation,
            expected_revision=pub1.snapshot.revision,
            requested_at=t2,
        )
    )
    assert pub2.snapshot is not None

    csv_path.write_text("id,name\n1,Ada\n2,Grace\n3,Linus\n", encoding="utf-8")
    r3 = IngestionRuntime(
        sources=sources,
        decoders=decoders,
        artifacts=FileArtifactStore(root=artifacts_root),
        versions=store,
        clock=lambda: t3,
    ).run(
        IngestionDefinition(
            name="customers",
            source=Source.file(path=str(csv_path)),
            decoder="csv",
            dataset="customers",
        )
    )
    assert r3.succeeded and r3.dataset_version is not None
    v3 = r3.dataset_version

    publisher.compare_and_publish(
        PublicationIntent(
            operation_id=PublicationOperationId.new(),
            dataset_version=v3,
            ingestion_run_id=r3.run.ingestion_run_id,
            correlation=r3.run.correlation,
            expected_revision=pub2.snapshot.revision,
            requested_at=t3,
        )
    )
    return store_root, ledger, v1.version_id, v2.version_id, v3.version_id


def test_db_render_ddl_outputs_ledger_and_target_sql() -> None:
    res = runner.invoke(app, ["db", "render-ddl", "--schema", "staging", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert "ledger" in payload["ddl"]
    assert "target" in payload["ddl"]
    assert '"staging"."_pyingest_target_loads"' in payload["ddl"]["target"]
    assert "pyingestkit_v2_publication_operation" in payload["ddl"]["ledger"]


def test_db_render_ddl_rejects_invalid_component() -> None:
    res = runner.invoke(app, ["db", "render-ddl", "--component", "unknown"])
    assert res.exit_code == int(ExitCode.VALIDATION_ERROR)


def test_governance_cli_ops_holds_rollback_and_gc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store_root, ledger, v1_id, v2_id, _v3_id = _seed_versions(tmp_path)
    monkeypatch.setattr(governance_cli, "_open_ledger", lambda dsn: ledger)

    ops_res = runner.invoke(app, ["governance", "ops", "--dataset", "customers", "--json"])
    assert ops_res.exit_code == 0, ops_res.output
    ops_payload = json.loads(ops_res.output)
    assert len(ops_payload["operations"]) == 3

    unresolved_res = runner.invoke(app, ["governance", "unresolved", "--json"])
    assert unresolved_res.exit_code == 0
    assert json.loads(unresolved_res.output)["unresolved_count"] == 0

    # Place a hold on v1 and verify GC plan excludes v1 from candidates
    hold_res = runner.invoke(
        app,
        [
            "governance",
            "hold-add",
            "--dataset",
            "customers",
            "--version",
            v1_id,
            "--store-root",
            str(store_root),
            "--reason",
            "incident-audit",
            "--json",
        ],
    )
    assert hold_res.exit_code == 0, hold_res.output

    holds_res = runner.invoke(app, ["governance", "holds", "--dataset", "customers", "--json"])
    assert holds_res.exit_code == 0
    assert len(json.loads(holds_res.output)["holds"]) == 1

    gc_held = runner.invoke(
        app,
        [
            "governance",
            "gc",
            "--dataset",
            "customers",
            "--store-root",
            str(store_root),
            "--keep-last",
            "1",
            "--json",
        ],
    )
    assert gc_held.exit_code == 0, gc_held.output
    assert v1_id not in json.loads(gc_held.output)["candidate_versions"]

    # Release hold, then rollback to v2 (so v2 is current and v3 is newest -> v1 is candidate)
    rel_res = runner.invoke(
        app,
        [
            "governance",
            "hold-release",
            "--dataset",
            "customers",
            "--version",
            v1_id,
            "--store-root",
            str(store_root),
            "--json",
        ],
    )
    assert rel_res.exit_code == 0
    assert json.loads(rel_res.output)["released"] is True

    rb_res = runner.invoke(
        app,
        [
            "governance",
            "rollback",
            "--dataset",
            "customers",
            "--version",
            v2_id,
            "--store-root",
            str(store_root),
            "--json",
        ],
    )
    assert rb_res.exit_code == 0, rb_res.output
    rb_payload = json.loads(rb_res.output)
    assert rb_payload["status"] == "succeeded"
    assert rb_payload["target_version_id"] == v2_id

    gc_plan = runner.invoke(
        app,
        [
            "governance",
            "gc",
            "--dataset",
            "customers",
            "--store-root",
            str(store_root),
            "--keep-last",
            "1",
            "--json",
        ],
    )
    assert gc_plan.exit_code == 0
    plan_payload = json.loads(gc_plan.output)
    assert plan_payload["mode"] == "plan_only"
    assert plan_payload["candidate_versions"] == [v1_id]

    gc_apply = runner.invoke(
        app,
        [
            "governance",
            "gc",
            "--dataset",
            "customers",
            "--store-root",
            str(store_root),
            "--keep-last",
            "1",
            "--apply",
            "--json",
        ],
    )
    assert gc_apply.exit_code == 0, gc_apply.output
    apply_payload = json.loads(gc_apply.output)
    assert apply_payload["mode"] == "apply"
    assert len(apply_payload["deletions"]) == 1
    assert apply_payload["deletions"][0]["version_id"] == v1_id
    assert apply_payload["deletions"][0]["status"] == "deleted"


def test_governance_unresolved_exits_with_uncertain_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store_root, ledger, v1_id, _, _ = _seed_versions(tmp_path)
    store = FileDatasetVersionStore(root=store_root)
    ref = store.get("customers", v1_id)
    run_id = IngestionRunId.new()
    ledger.register(
        PublicationIntent(
            operation_id=PublicationOperationId.new(),
            dataset_version=ref,
            ingestion_run_id=run_id,
            correlation=CorrelationContext(ingestion_run_id=str(run_id)),
            expected_revision=PublicationRevision.initial(),
            requested_at=datetime.now(UTC),
        )
    )
    monkeypatch.setattr(governance_cli, "_open_ledger", lambda dsn: ledger)

    res = runner.invoke(app, ["governance", "unresolved", "--json"])
    assert res.exit_code == int(ExitCode.PUBLICATION_UNCERTAIN)
    assert json.loads(res.output)["unresolved_count"] == 1
