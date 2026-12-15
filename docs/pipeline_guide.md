# Retail data pipeline: learn by building

A local batch pipeline using Python 3.12, PostgreSQL 17, Psycopg 3, and Docker
Compose. It ingests real retail invoice lines, validates and transforms them,
and produces daily sales and customer summaries. GitHub Actions checks changes on pushes
and pull requests.

## Current architecture

```text
UCI workbook ZIP -> prepare_data.py -> CSV
                                      |
                              load_postgres.py
                                      |
                                  raw_orders
                                      |
                            transform_postgres.py
                              /               \
                      staging_orders     rejected_orders
                            |-- daily_sales
                            |-- customer_analytics.py -> customer_analytics
```

The runner executes these stages sequentially and stops on failure. The default
sample selects the first 10,000 numeric, non-cancellation invoice IDs in source
order and retains all their lines. This is not a random sample.

For the current dataset and rules, expected results are 224,802 raw lines,
223,415 accepted lines, 1,387 rejected lines, and 155 daily summaries.
These counts describe the sample rather than hardcoded validation requirements.
The fourth stage produces 2,856 identified customer summaries, including 1,495
repeat customers (52.35%), with a snapshot date of 2011-06-17 for this sample.

## Setup

Start Docker Desktop in Linux container mode. Run commands in PowerShell from
this project folder. PostgreSQL and the Python dependencies run inside Docker.
A separate Windows PostgreSQL installation is not required.

For a new checkout, create `.env` in the project root and replace the sample
password before initializing the database.

```dotenv
POSTGRES_USER=retail_user
POSTGRES_PASSWORD=replace_with_your_local_password
POSTGRES_DB=retail
```

Existing users should retain the credentials used to initialize their database.
Changing `.env` does not change an existing database user's password. The file is
ignored by Git and excluded from the Docker build context.

```powershell
docker compose config --quiet
docker compose up -d postgres
docker compose exec postgres pg_isready -U retail_user -d retail
```

Wait for PostgreSQL to report that it is accepting connections. If you choose
other user/database names, adjust the `psql` and `pg_isready` commands accordingly.

## Run the pipeline

```powershell
docker compose run --rm --build pipeline
```

The image installs dependencies from `requirements.txt`. Rebuild after changing
scripts, SQL, dependencies, or the Dockerfile. For unchanged code, rerun with
`docker compose run --rm pipeline`. Run one pipeline instance at a time.

The source ZIP is downloaded if absent and reused on later runs. CSV extraction
and database refresh run again each time. The runner prints step timings and
saves output in `logs/`. Filenames use UTC timestamps. Child-script output appears
when that step finishes, so extraction may be quiet for a while.

Inspect `$LASTEXITCODE` immediately afterward. Zero means success. A failed stage
produces a nonzero exit code and prevents later stages from starting. Fix the
cause shown in the log and rerun. Automatic scheduling and retries are not yet
configured.

## Connect and inspect results

```powershell
docker compose run --rm pipeline python scripts/check_postgres.py
docker compose exec postgres psql -U retail_user -d retail
```

Inside `psql`, query the summaries and display stored pence as pounds.

```sql
SELECT sale_date, order_count, units_sold,
       ROUND(gross_sales_pence / 100, 2) AS gross_sales_gbp
FROM daily_sales
ORDER BY sale_date
LIMIT 10;
```

Exit with `\q`. The Python container connects to hostname `postgres` through
Compose networking. A database client on Windows connects to `localhost:5432`.
Compose passes `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, and `PGDATABASE` to Python.

Individual stages can also be run for troubleshooting, after building the image.

```powershell
docker compose run --rm pipeline python scripts/prepare_data.py
docker compose run --rm pipeline python scripts/load_postgres.py
docker compose run --rm pipeline python scripts/transform_postgres.py
docker compose run --rm pipeline python scripts/customer_analytics.py
```

## Customer analytics

Each row represents one identified customer. The fourth pipeline stage reads
accepted lines from `staging_orders`, excludes NULL customer IDs, and groups by
`customer_id`. The 63,291 accepted lines without customer IDs in this sample
remain included in overall sales analytics. All metrics describe observed
purchases in the selected sample and accepted portions of invoices.

| Field | Calculation and meaning |
| --- | --- |
| `customer_id` | Source customer identifier and primary key |
| `snapshot_date` | Latest staging sale date plus one day, shared by all customers |
| `order_count` | Count of distinct invoice numbers for this customer |
| `line_item_count` | Number of accepted invoice lines |
| `units_purchased` | Sum of quantities across those lines |
| `total_spend_pence` | Sum of quantity multiplied by unit price in pence |
| `average_order_value_pence` | Total spend divided by distinct invoice count, rounded to two decimal places in pence |
| `first_purchase_date` | Earliest accepted purchase date observed for the customer |
| `last_purchase_date` | Latest accepted purchase date observed for the customer |
| `recency_days` | Snapshot date minus last purchase date |
| `observed_customer_age_days` | Snapshot date minus first observed purchase date |
| `is_repeat_customer` | True when the customer has at least two distinct invoices |

For example, two invoices worth 375 and 500 pence give total spending of 875
pence and an average order value of 437.50 pence. If purchases occurred on
December 1 and 2 and the snapshot is December 3, recency is one day and observed
customer age is two days. The age measures the observed history, not the person's
age or their true lifetime relationship with the retailer.

The snapshot uses the dataset's date range rather than today's date. Repeated
purchases describe historical behavior and are not a prediction of future orders.
An invoice with rejected lines contributes only its accepted value.

The SQL performs a full refresh. Python verifies customer coverage, each customer's
purchase metrics, and the derived dates, average, and repeat flag before committing.
Staging is locked against writes during this transaction. A failed check restores
the previously committed customer table. The table holds the latest snapshot only.
Future ML training will require historical cutoffs that exclude future purchases
from the input features.

```sql
SELECT customer_id, order_count,
       ROUND(total_spend_pence / 100, 2) AS total_spend_gbp,
       recency_days, is_repeat_customer
FROM customer_analytics
ORDER BY total_spend_pence DESC, customer_id
LIMIT 10;
```

## Storage

| Location | Purpose |
| --- | --- |
| `data/source/online-retail.zip` | Original archive containing `Online Retail.xlsx` |
| `docker-output/raw/orders_10000.csv` | Extracted line items used by the Docker pipeline |
| `docker-output/raw/orders_10000.manifest.json` | Selection rule, counts, and SHA-256 hashes |
| `logs/` | Pipeline execution output and timings |
| Compose volume `postgres_data` | PostgreSQL files managed by Docker |
| `data/warehouse/` and `docker-output/warehouse/` | Earlier SQLite database locations |

Compose bind-mounts the source, CSV output, and log folders. PostgreSQL uses a
named volume, normally prefixed with the Compose project name. The warehouse
folder mount remains for the earlier SQLite implementation.

`--rm` removes the finished pipeline container while mounted data remains.
Use `docker compose stop postgres` to stop the database. Recreating its container
reattaches the named volume. `docker compose down -v` deletes that volume and its
database data, so it is not a routine local shutdown command.

## Validation and recovery

Raw source fields remain text except for the source-row identifier. Staging
requires positive whole-number quantities, positive prices convertible to whole
pence within a small tolerance, and valid timestamps in the expected source
format. The tolerance handles numerical artifacts inherited from Excel. Missing
customer IDs are allowed and become SQL NULL. Rejected lines retain their source
values and the first rejection reason.

Accepted prices are stored in integer pence. Daily sales use exact whole-pence
totals. An invoice with rejected lines contributes only its accepted lines.
These figures describe gross sales in the sample, not net revenue after returns.

Before committing, the transformation runner verifies row-count balance, exactly
one destination per source ID, and agreement of every daily metric with staging.
The PostgreSQL SQL file contains no explicit commit. Psycopg manages the
transaction and rolls back on SQL errors or failed validation. Raw data is locked
against writes during transformation. Rejected records alone do not fail a run.

Loading and transformation are separate transactions. If loading succeeds but
transformation fails, raw data is updated while the previous transformed tables
remain. Treat the overall run as failed until a corrected rerun succeeds.
Customer analytics has its own transaction too. If that stage fails, earlier
stages may already be committed while the previous customer summaries remain.

## Tests and CI

With PostgreSQL running and ready, execute the full suite inside Docker.

```powershell
docker compose run --rm --build -e RUN_POSTGRES_TESTS=1 -v ./tests:/app/tests:ro pipeline python -m unittest discover -s tests -v
```

PostgreSQL tests use small fixture CSVs and a unique test schema for each test.
They remove those schemas afterward. The configured user needs schema-creation
permission. Tests cover expected values, repeated loads, failed ingestion, and
rollback after row-count, routing, or daily-summary validation failures. Runner
tests check process order and stopping after failures.
Customer tests verify known purchase histories, exclusion of unidentified lines,
unchanged results on reruns, and restoration after coverage, purchase-metric,
or derived-metric validation failures. ML and assistant tests also cover historical
label windows, model persistence, scoring rollback, tool validation, and factual formatting.

For offline checks, first install `requirements.txt` in your Python environment, then run
`python -m unittest discover -s tests -v`. Database tests are skipped unless
`RUN_POSTGRES_TESTS=1`. The project-local bootstrap interpreter, when present, can
run offline checks through `.tools/python/python.exe`.

GitHub Actions runs offline checks, builds the image, starts PostgreSQL 17, and
runs the full suite with disposable CI credentials. It removes its CI database
volume afterward. Tests do not download the retail dataset. Verify the latest
result on the repository's Actions tab after pushing. Deployment/CD is not yet
configured.

## Project files

| File | Purpose |
| --- | --- |
| `scripts/run_pipeline.py` | Sequential execution, timings, logs, and failure handling |
| `scripts/prepare_data.py` | Download and extract complete invoices to CSV |
| `scripts/check_postgres.py` | Test the Python/database connection |
| `scripts/load_postgres.py` | Transactional raw loading using PostgreSQL COPY |
| `scripts/transform_postgres.py` | Run transformations, validate, and commit |
| `sql/03_transform_postgres.sql` | PostgreSQL parsing, rejection rules, and sales tables |
| `scripts/customer_analytics.py` | Build customer summaries and validate before committing |
| `sql/04_customer_analytics.sql` | Customer table definition and aggregation |
| `tests/test_postgres.py` | PostgreSQL integration and rollback tests |
| `tests/test_runner.py` | Runner ordering and failure tests |
| `requirements.txt` | Python dependencies installed during image build |
| `Dockerfile`, `.dockerignore` | Image definition and build exclusions |
| `compose.yaml` | Services, environment variables, networking, and mounts |
| `.github/workflows/ci.yml` | Automated checks on pushes and pull requests |
| `docs/data_dictionary.md` | Source fields and dataset provenance |
| `docs/learning_path.md` | Learning milestones and future topics |

## Earlier SQLite implementation

`load_raw.py`, `transform.py`, `explore.py`, `sql/01_explore.sql`, and
`sql/02_transform.sql` belong to the earlier SQLite lesson. They use Python's
standard library and `data/warehouse/retail.sqlite` when run locally.
`test_pipeline.py` and `test_transform.py` retain tests for that implementation.
The current `run_pipeline.py` selects the PostgreSQL scripts and requires Psycopg
and database environment settings, supplied by the Docker setup above.

## Git workflow

Repository: [retail-data-pipeline](https://github.com/ambatinitheesh/retail-data-pipeline).
Commit code and documentation. Keep `.env`, downloaded data, databases, logs,
and local Python installations out of Git.

```powershell
git status
git diff
git check-ignore .env
git add README.md
git diff --cached --check
git diff --cached --stat
```

Stage other intended files explicitly. After reviewing changes and test results,
commit with a descriptive message, push, and check GitHub Actions.

## Data attribution

Chen, D. (2015). *Online Retail*. UCI Machine Learning Repository.
[Dataset DOI](https://doi.org/10.24432/C5BW33).

The [UCI dataset](https://archive.ics.uci.edu/dataset/352/online+retail) is licensed
under Creative Commons Attribution 4.0 International (CC BY 4.0). Our derived CSV
selects invoices, converts Excel dates to ISO timestamp strings, and adds
`SourceRow`. It preserves source values and duplicate line items. Validation and
cleaning occur in the subsequent database transformations.


## Historical ML snapshots and saved models

These commands are separate from the four-stage data refresh:

```powershell
docker compose build pipeline assistant
docker compose run --rm pipeline python scripts/customer_training.py --snapshot-date 2011-04-01
docker compose run --rm pipeline python scripts/customer_training.py --snapshot-date 2011-05-01
docker compose run --rm pipeline python scripts/train_customer_model.py
```

Features use purchases strictly before the snapshot. Labels cover the following
30 days, starting on the snapshot date. April has 2,134 eligible customers and
556 positive labels; May has 2,434 and 752. May is development evaluation data,
not an untouched final test. The source is a selected invoice sample, so an
unobserved purchase is not proof a customer stopped buying.

Each training run writes a fitted scaler/classifier and JSON evaluation report
under `artifacts/<run-id>/`. This directory is mounted into Docker and ignored
by Git. Use the actual run ID printed by training:

```powershell
docker compose run --rm pipeline python scripts/score_customers.py --model-run-id YOUR_RUN_ID
```

Scoring replaces only the matching date/model combination transactionally.
For the recorded run `20261214T100700Z_b06e224e`, June 17 has 2,856 scored
customers, 535 above the 0.50 threshold, and a sum of probabilities of 947.13.
These are different quantities. June outcomes are unavailable for evaluation.
Load only model files you trust, using the matching dependency versions.

## Local assistant and database tools

Install Ollama on Windows and download `qwen3:1.7b`. Ollama runs on the host;
the assistant container reaches it at `http://host.docker.internal:11434`.
No hosted model API or API key is used. The small CPU model can make mistakes;
query validation and direct formatting protect supported paths, not arbitrary
natural-language correctness. The model uses a 4,096-token context window.

For a new database, connect as the owner and create the assistant role once:

```sql
CREATE ROLE retail_assistant LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE retail TO retail_assistant;
GRANT USAGE ON SCHEMA public TO retail_assistant;
GRANT SELECT ON public.customer_predictions, public.customer_analytics,
    public.daily_sales, public.staging_orders TO retail_assistant;
ALTER ROLE retail_assistant SET default_transaction_read_only = on;
ALTER ROLE retail_assistant SET statement_timeout = '5s';
ALTER ROLE retail_assistant SET lock_timeout = '2s';
```

Set its password with `\password retail_assistant` in psql, and add the same
password as `ASSISTANT_DB_PASSWORD` in your ignored `.env`. Do not recreate an
existing role. Tables must exist before grants; grants must be reapplied if
tables are dropped and recreated. The pipeline keeps its own owner credentials.

```powershell
docker compose run --rm assistant python scripts/insight_tools.py snapshots
docker compose run --rm assistant python scripts/insight_tools.py schema
docker compose run --rm assistant python -u scripts/local_assistant.py "How many customers are predicted to buy in the latest prediction snapshot?"
docker compose run --rm assistant python -u scripts/local_assistant.py "Show the top five customers for the latest prediction snapshot."
```

The narrow latest-buyer-count question uses a direct Python workflow. Other
questions use a bounded loop (six model rounds, eight tool calls). Prediction
identifiers are checked against database records. Explicit latest requests
resolve the greatest snapshot date, rejecting ambiguous model runs. Invalid
arguments do not execute. Counts and currency for supported summaries are
formatted by Python. The terminal shows tool requests and source results.
Each invocation starts a new conversation; there is no browser interface yet.

The SQL analysis tool accepts a limited SELECT vocabulary over four approved
tables. It rejects writes, arbitrary functions, CTEs, casts, and other unsupported
syntax. Reads use a restricted role, a five-second statement timeout, a two-second
lock timeout, and a 100-row output cap. Parsing is not a complete security sandbox
or proof that a query answers the business question correctly.

After source changes, rebuild both images: tests run with `pipeline`, while chat
runs with `assistant`. Local tests are bind-mounted, but scripts are copied at
image build time. Models, artifacts, passwords, and data stay out of Git.


## Reviewed SQL exploration (hybrid mode)

Use predefined tools for common questions, or opt into SQL generation for new
questions. This explicit mode avoids relying on the small model to select a
schema tool before writing SQL. Python retrieves the approved schema, sends it
with the question to local Ollama, and requests a structured SQL proposal.
No hosted model or external API is involved.

```powershell
docker compose build pipeline assistant
docker compose run --rm assistant python -u scripts/local_assistant.py --explore --table staging_orders --preview-only "Which five countries generated the most sales? Show sales in pounds."
docker compose run --rm assistant python -u scripts/local_assistant.py --explore --table staging_orders "Which five countries generated the most sales? Show sales in pounds."
```

The preview command only reads schema metadata; it never executes the generated
analytical query. The interactive command prints the normalized SQL and asks
`Execute the SQL shown above? Type yes to approve:`. Only `yes` approves; empty
input, `no`, EOF, or cancellation declines. Keep stdin attached (do not use
Compose `-T` when you need an interactive prompt). Review the selected columns,
units, filters, aggregations, and ordering before approving. Approval covers that
exact displayed query only. A failed execution does not trigger an unreviewed
replacement query.

The proposal gets at most one corrective attempt if SQL syntax or schema checks
fail. Unknown or ambiguous columns, unavailable tables, unsupported SQL syntax,
and writes are rejected before approval. For missing data the model can return
`sql=null` with a clarification. The model rationale is explicitly unverified.
The query results are displayed as a table with original column names and values;
the LLM does not rewrite the returned numbers or currency. An empty result is
reported as no matching rows, not proof that the activity never happened.

Exploration currently supports one SELECT over one table without table aliases.
Joins, CTEs, subqueries, arbitrary functions, and casts are not supported in this
first model-generated version (the lower-level SQL tool supports a wider subset). It is a learning workflow with a restricted database role,
not an arbitrary-SQL sandbox. Syntactic validity and column existence do not prove
business correctness; review is still needed. Questions about unavailable data
can be answered incorrectly by a small model, so inspect the proposed query.

Implementation: `scripts/reviewed_sql.py`; regression tests:
`tests/test_reviewed_sql.py`. Tests simulate model proposals and approval rather
than requiring Ollama or silently approving queries against your real data.
These commands are one-question terminal sessions. The browser interface adds persistent conversations; see the main README for setup.


For the 1.7B model, use `--table staging_orders` for country/product sales,
`--table daily_sales` for date summaries, `--table customer_analytics` for customer
history, or `--table customer_predictions` for stored scores. This focuses the
schema sent to the model and also limits the accepted table in its proposal.
Without `--table`, all four approved schemas are supplied. The model may still
produce invalid SQL or an incorrect missing-data explanation; these are reported
rather than executed as queries. A clarification is a model assessment, not a
verified statement about the schema.


Currency guard: an output named `*_gbp` that references `*_pence` columns must
convert the complete expression with `/ 100.0` (optionally wrapped in ROUND).
Other mathematically equivalent forms may be conservatively rejected. This
catches the observed model mistake of labelling pence as pounds; it is not a
complete unit-analysis system. The live country-sales preview produced the
correct aggregate after this check requested one correction. No generated
analytical query was executed during that preview.

Validation at the SQL exploration milestone: 45 tests passed, covering the existing pipeline,
scoring, assistant dispatch, SQL review ordering, rejection before approval,
missing data, empty results, focused schema, and currency conversion.
