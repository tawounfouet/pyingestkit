from __future__ import annotations

import json
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from pyingestkit.adapters.filesystem import (
    FileArtifactStore,
    FileConditionalDatasetPublisher,
    FileDatasetVersionStore,
)
from pyingestkit.adapters.filesystem.conditional_publisher import _interprocess_lock
from pyingestkit.adapters.formats.json import JsonDecoder
from pyingestkit.adapters.memory import MemoryPublicationLedger
from pyingestkit.application.decoders import DecoderRegistry
from pyingestkit.application.runtime import IngestionRuntime
from pyingestkit.application.sources import SourceRegistry
from pyingestkit.cli.app import app
from pyingestkit.cli.commands import replay as replay_module
from pyingestkit.cli.exit_codes import ExitCode
from pyingestkit.domain.artifacts import (
    ArtifactKind,
    ArtifactRetention,
    PutArtifactRequest,
)
from pyingestkit.domain.governance import (
    PublicationIntent,
    PublicationOperationId,
    PublicationSnapshot,
)
from pyingestkit.domain.ingestion import IngestionDefinition
from pyingestkit.domain.resources import ResourceReference
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.domain.sources import Source

_NOW = datetime(2026, 10, 25, 8, 0, 0, tzinfo=UTC)


def _setup_workspace_with_dataset(tmp_path: Path) -> tuple[str, str, str]:
    config_file = tmp_path / "pyingest.yaml"
    config_file.write_text(
        f"""
runtime:
  workspace: {tmp_path}
artifacts:
  backend: local
metadata:
  backend: sqlite
"""
    )

    artifact_store = FileArtifactStore(root=tmp_path)
    version_store = FileDatasetVersionStore(root=tmp_path)

    source_run_id = IngestionRunId.new()
    raw_content = b'{"records": [{"id": 1, "sku": "A1"}]}'
    raw_put = artifact_store.put(
        PutArtifactRequest(
            ingestion_run_id=source_run_id,
            correlation=CorrelationContext(ingestion_run_id=str(source_run_id)),
            kind=ArtifactKind.RAW,
            name="test.raw",
            content=raw_content,
            media_type="application/json",
            source_resource=ResourceReference(
                namespace="test",
                resource_id="res-1",
                locator="file:///tmp/test.json",
            ),
            source_acquired_at=_NOW,
            retention=ArtifactRetention(retain=True),
        )
    )
    assert raw_put.reference is not None

    decoders = DecoderRegistry()
    decoders.register(JsonDecoder())
    runtime = IngestionRuntime(
        sources=SourceRegistry(),
        decoders=decoders,
        artifacts=artifact_store,
        versions=version_store,
        publisher=version_store,
        clock=lambda: _NOW,
    )
    definition = IngestionDefinition(
        name="orders_ingest",
        source=Source.file(path="/tmp/test.json"),
        decoder="json",
        dataset="orders",
    )
    ingestion = runtime.execute_from_raw(
        definition,
        raw_artifact=raw_put.reference,
        raw_content=raw_content,
        publish=True,
        ingestion_run_id=source_run_id,
        correlation=CorrelationContext(ingestion_run_id=str(source_run_id)),
    )
    assert ingestion.dataset_version is not None
    version_id = ingestion.dataset_version.version_id
    return "orders", version_id, str(source_run_id)


def test_replay_cli_help() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["replay", "--help"])
    assert result.exit_code == 0
    # Rich forces colours on GitHub Actions and styles "--" apart from the option name.
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--dataset" in output
    assert "-d" in output
    assert "--version" in output
    assert "-v" in output
    assert "--publish" in output


def test_replay_cli_version_requires_dataset() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["replay", "-v", "sha256-abcdef"])
    assert result.exit_code == 2
    assert "Missing option '--dataset' / '-d'" in result.output


def test_replay_cli_provenance_execution(tmp_path: Path) -> None:
    dataset_id, version_id, source_run_id = _setup_workspace_with_dataset(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "replay",
            "-d",
            dataset_id,
            "-v",
            version_id,
            "--workspace",
            str(tmp_path),
            "--config",
            str(tmp_path / "pyingest.yaml"),
        ],
    )
    assert result.exit_code == 0
    assert "Replay Provenance Execution" in result.output
    assert "MATCHED" in result.output
    assert dataset_id in result.output


def test_replay_cli_provenance_json_with_publish(tmp_path: Path) -> None:
    dataset_id, version_id, source_run_id = _setup_workspace_with_dataset(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "replay",
            "-d",
            dataset_id,
            "-v",
            version_id,
            "--publish",
            "--json",
            "--workspace",
            str(tmp_path),
            "--config",
            str(tmp_path / "pyingest.yaml"),
        ],
    )
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["dataset_id"] == dataset_id
    assert data["version_id"] == version_id
    assert data["source_run_id"] == source_run_id
    assert data["matched"] is True
    assert data["succeeded"] is True
    assert data["published"] is True
    assert data["publication_status"] == "succeeded"
    assert data["lineage_id"] is not None


class _FastPublisher(FileConditionalDatasetPublisher):
    """Real publisher that gives up quickly on a held lock."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options, lock_timeout_seconds=0.05)


class _OvertakenPublisher(FileConditionalDatasetPublisher):
    """Real publisher overtaken by another writer after it read the current revision."""

    def inspect(self, dataset_id: str) -> PublicationSnapshot:
        observed = super().inspect(dataset_id)
        assert observed.published_dataset is not None
        run_id = IngestionRunId.new()
        FileConditionalDatasetPublisher(
            store=self.store, ledger=MemoryPublicationLedger()
        ).compare_and_publish(
            PublicationIntent(
                operation_id=PublicationOperationId.new(),
                dataset_version=observed.published_dataset.version,
                expected_revision=observed.revision,
                ingestion_run_id=run_id,
                correlation=CorrelationContext(ingestion_run_id=str(run_id)),
                requested_at=_NOW,
            )
        )
        return observed


class _InterruptedPublisher(FileConditionalDatasetPublisher):
    """Real publisher interrupted just after it replaced the pointer."""

    def __init__(self, **options: Any) -> None:
        def interrupt(phase: str) -> None:
            if phase == "after_replace":
                raise OSError("interrupted")

        super().__init__(**options, fault_injector=interrupt)


@pytest.mark.parametrize("json_output", [True, False])
@pytest.mark.parametrize(
    "publisher, lock_held, status, exit_code",
    [
        (_FastPublisher, True, "failed", ExitCode.EXECUTION_FAILURE),
        (_OvertakenPublisher, False, "conflict", ExitCode.PUBLICATION_CONFLICT),
        (_InterruptedPublisher, False, "unknown_outcome", ExitCode.PUBLICATION_UNCERTAIN),
    ],
)
def test_replay_cli_exit_code_reports_the_publication_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publisher: type[FileConditionalDatasetPublisher],
    lock_held: bool,
    status: str,
    exit_code: ExitCode,
    json_output: bool,
) -> None:
    dataset_id, version_id, _ = _setup_workspace_with_dataset(tmp_path)
    monkeypatch.setattr(replay_module, "FileConditionalDatasetPublisher", publisher)
    lock_path = tmp_path / "published" / dataset_id / ".current.governance.lock"
    arguments = ["replay", "-d", dataset_id, "-v", version_id, "--publish"]
    arguments += ["--workspace", str(tmp_path), "--config", str(tmp_path / "pyingest.yaml")]
    if json_output:
        arguments.append("--json")

    with _interprocess_lock(lock_path, timeout_seconds=1) if lock_held else nullcontext():
        result = CliRunner().invoke(app, arguments)

    assert result.exit_code == exit_code
    if json_output:
        data = json.loads(result.stdout)
        assert data["published"] is False
        assert data["publication_status"] == status
        assert data["publication_error"].startswith("governance.filesystem.")
    else:
        assert status.upper() in result.output
