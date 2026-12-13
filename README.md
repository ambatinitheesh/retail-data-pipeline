# Retail data pipeline: learn by building

Our first milestone: acquire real retail records, preserve a raw CSV, load a local
SQL database, and inspect its quality. This stage needs no paid services, Docker,
or third-party Python packages. It is designed for a Windows laptop with 8 GB RAM.

## Run with Docker Desktop

Start Docker Desktop in Linux container mode. From the project root in VS Code, run

```powershell
docker compose run --rm --build pipeline
```

The Dockerfile packages Python 3.12, the scripts and SQL. Compose starts a
container that runs the same three steps as the local command. The first build
downloads Python. Subsequent builds can reuse cached layers.

Compose shares the source ZIP in `data/source/` and run logs in `logs/` with
Windows. It maps the container's `/app/data/raw` and `/app/data/warehouse` to
`docker-output/raw/` and `docker-output/warehouse/` on Windows. This keeps the
original local database separate. The `--rm` flag removes the finished container.
The files in those mounted folders survive, including `docker-output/warehouse/retail.sqlite`.

For a rerun with unchanged code, use `docker compose run --rm pipeline`.
After editing scripts or SQL, include `--build` again. Run one job at a time.

## Run directly in VS Code

Open this folder in VS Code and use Terminal > New Terminal (PowerShell).
This workspace has a project-local Python 3.12.10 runtime under `.tools/python`.
It is a bootstrap runtime, not a full development installation or a virtual environment.
Before adding external packages, install a full Python distribution and create `.venv`.
The downloaded runtime and all data stay out of Git.

Run the whole pipeline with one command:

```powershell
& .\.tools\python\python.exe scripts\run_pipeline.py
```

It prepares the 10,000-invoice CSV, loads raw data, then transforms and validates it.
Each step starts only after the previous step succeeds. The terminal shows step status,
duration, and output; the same output is saved to a unique file in `logs/` (ignored by
Git). Log filenames use UTC timestamps. Child-script output appears when that step
finishes, so extraction may be quiet for a while. The source ZIP is reused if present;
CSV extraction and database transformations run again on each invocation.

If a step fails, later steps do not start and the command exits with code 1. In
PowerShell, inspect `$LASTEXITCODE` immediately afterward (0 means success).
Read the log, fix the cause, then rerun the command. No automatic retries or schedule
are configured yet. Run only one pipeline instance at a time.

Each database stage has its own transaction; this is not one transaction across the
whole pipeline. If loading succeeds but transformation fails, raw data is new while
the previous derived tables remain. Treat the run as failed until a rerun succeeds.

You can also run individual stages for learning and troubleshooting:

```powershell
# Reproduce the source-to-CSV extraction (uses the cached download when present).
& .\.tools\python\python.exe scripts\prepare_data.py

# Load the raw data into SQLite. Safe to rerun: replaces the table in a transaction.
& .\.tools\python\python.exe scripts\load_raw.py

# Execute the queries in sql/01_explore.sql.
& .\.tools\python\python.exe scripts\explore.py

# Transform, check row routing and sales totals, and commit only on success.
& .\.tools\python\python.exe scripts\transform.py

# Run tests without downloading data.
& .\.tools\python\python.exe -m unittest discover -s tests -v
```

On another computer with Python 3.12+ installed, replace
`& .\.tools\python\python.exe` with `python`. No pip install is needed for this stage.

## Understand the files

| Path | Purpose |
| --- | --- |
| `data/source/online-retail.zip` | Original UCI download, unchanged |
| `data/raw/orders_10000.csv` | Selected invoices, with all associated item rows |
| `data/raw/orders_10000.manifest.json` | Selection rule, counts, source and output hashes |
| `data/warehouse/retail.sqlite` | Local database containing `raw_orders` |
| `scripts/prepare_data.py` | Download and workbook-to-CSV extraction |
| `scripts/load_raw.py` | Transactional full-refresh ingestion |
| `scripts/run_pipeline.py` | Runs stages sequentially, stops on failure, and records timings/logs |
| `sql/01_explore.sql` | Initial queries and your SQL exercises |
| `sql/02_transform.sql` | Validation rules, accepted/rejected rows, and daily sales |
| `scripts/transform.py` | Executes transformations and automatic checks in one transaction |
| `docs/data_dictionary.md` | Fields, provenance, and sampling limitations |
| `docs/learning_path.md` | Stages, system-design questions, and future AWS work |
| `.github/workflows/ci.yml` | Tests on GitHub pushes and pull requests |

## First learning session

1. Read the data dictionary. Explain the difference between an invoice and a line item.
2. Run the SQL exploration. Check the distinct invoice count is 10,000.
3. Complete the exercises at the end of `sql/01_explore.sql`.
4. Run ingestion twice. Explain why the number of rows does not double.
5. Read `load_raw.py` and explain what happens if an insert fails halfway through.

The first selection excludes cancellation invoices, but still retains adjustments,
zero prices, missing values, and other source issues. Do not call the raw sum of
quantity times price "net revenue". Define business rules before creating sales tables.

## Automatic transformation checks

Run Python locally in the VS Code terminal; no notebook or web server is required.
The transformation runner checks counts, verifies that each raw `SourceRow` occurs
exactly once across accepted and rejected rows, and reconciles daily sales against
accepted lines. Any SQL error or failed check rolls back the transformation, preserving
previous output tables. On the first run, failure leaves no new output tables.
Rejected source records are expected and do not themselves fail the pipeline.

The SQL file intentionally starts a transaction without committing it. Always execute
it through `transform.py`, which checks results before committing. Its final SELECT
statements are inspection queries; `executescript` does not print their result sets.
The runner prints its own PASS messages and counts. Raw ingestion and transformation
are separate transactions; after reloading raw data, rerun transformations to refresh
the derived tables. This is a manual command with automatic validation, not a schedule.

## Git and daily work

Repository: https://github.com/ambatinitheesh/retail-data-pipeline (private).
The local remote is named `origin`. Commits use your GitHub profile name and
GitHub noreply email. After the initial publication, use this daily workflow:

```powershell
git status
git diff
git add README.md scripts sql docs tests .github .vscode .gitignore
git commit -m "Describe the specific change you learned and made"
git push
```

Review changes before each commit. Commit code and documentation; reproduce the
dataset locally. CI means automatic checks on code changes. This starter has CI
configuration, but no deployment target or CD yet. Its hosted run is only verified
after pushing to GitHub.

## Data attribution

Chen, D. (2015). *Online Retail*. UCI Machine Learning Repository.
https://doi.org/10.24432/C5BW33

Dataset: https://archive.ics.uci.edu/dataset/352/online+retail

Data license: Creative Commons Attribution 4.0 International (CC BY 4.0).
Our derived CSV selects invoices, converts Excel date serials into ISO date/time
strings, and adds `SourceRow`. It does not clean or deduplicate line items.
