# Installation

PyIngestKit 2.x requires Python 3.11 or newer and is qualified on Python **3.11, 3.12, 3.13 and 3.14**.

## Install PyIngestKit

The current stable release is **2.2.1**.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install "pyingestkit==2.2.1"
```

You can also install a downloaded release wheel directly with SHA-256 verification from GitHub Releases:

```bash
python -m pip install ./pyingestkit-2.2.1-py3-none-any.whl
```

See the [PyIngestKit 2.2.1 release notes](../releases/v2.2.1.md).

## Optional extras

The base installation stays lightweight and provider-neutral (`pydantic`, `PyYAML`, `python-dotenv`). Install only the optional extras your deployment needs:

| Extra | Capabilities | Dependencies Installed |
| :--- | :--- | :--- |
| `pyingestkit` *(base)* | V2 runtime, Filesystem, Memory ledger, CSV & JSON(L) decoders, stdlib observability | `pydantic`, `PyYAML`, `python-dotenv` |
| `pyingestkit[cli]` | `pik` CLI (`doctor`, `replay`, `governance`, `db`) | `typer`, `rich`, `SQLAlchemy` |
| `pyingestkit[http]` | Hardened HTTP(S) acquisition, SSRF protection, OAuth 2.0, pagination | `httpx`, `httpcore` |
| `pyingestkit[postgres]` | PostgreSQL `UPSERT`/`MERGE` targets, `PostgresPublicationLedger` | `SQLAlchemy`, `psycopg[binary]` |
| `pyingestkit[s3]` | S3-compatible artifact/version stores, CAS publisher, GC, multipart | `boto3` |
| `pyingestkit[parquet]` | V2 `ParquetDecoder` (row-group bounded) and V1 `ParquetParser` | `pyarrow` |
| `pyingestkit[excel]` | V2 `ExcelDecoder` (read-only `.xlsx`) and V1 `ExcelParser` | `openpyxl` |
| `pyingestkit[observability]` | Optional `OpenTelemetryObserver` metrics bridge | `opentelemetry-api` |

```bash
python -m pip install "pyingestkit[http,postgres,s3,cli]"
python -m pip install "pyingestkit[parquet,excel,observability]"
```

For qualified provider boundaries, see the [Provider Compatibility Matrix](../reference/provider-compatibility-v2.md).

## Install from a checkout

For framework development:

```bash
git clone https://github.com/tawounfouet/pyingestkit.git
cd pyingestkit
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev,cli,http,postgres,s3,excel,parquet,observability]"
```

## Verify the installation

```bash
python -c "import pyingestkit; print(pyingestkit.__version__)"
python -c "from pyingestkit import IngestionDefinition, IngestionRuntime, Source; print('PyIngestKit V2 API OK')"
```

If you installed `[cli]`, run the built-in environment self-check:

```bash
pik doctor
```

## Documentation contributors

Documentation tooling is repository tooling rather than a runtime package requirement:

```bash
python -m pip install -r docs/requirements.txt
make docs-build
make docs-serve
```

Continue with the [2.x Quickstart](quickstart.md).

## Existing V1 applications

Do not treat 2.x as an alias-compatible V1 upgrade. Applications still depending on `Job`, `Pipeline`, `Step`, `Runner` or the V1 operator CLI should review the [V1 to V2 migration guide](../guides/migrate-v1-to-v2.md) before upgrading.
