# Retail Notebook — learn data engineering by building

A local project that turns a real retail workbook into a tested PostgreSQL pipeline,
customer analytics, a purchase prediction model, and a browser chat interface.
For learners comfortable with SQL and basic Python.

![Retail Notebook chat interface](docs/screenshots/chat-home.png)

**Python · PostgreSQL · Docker Compose · scikit-learn · Ollama · GitHub Actions**

## What you can build

- Ingest complete invoices, retain rejected records, and reconcile every source row.
- Analyze daily sales and customer purchase histories with SQL.
- Train on historical snapshots and score customers without future-data leakage.
- Ask questions locally, inspect source results, and approve generated SQL before execution.
- Start, search, reopen, rename, export, and delete saved conversations. No login required.

This is a learning project. Kafka, Spark, dbt, Airflow, cloud deployment, and
production availability are later lessons.

## Architecture

```text
UCI workbook -> Python extraction -> CSV -> PostgreSQL raw_orders
                                                |
                                       validate + transform
                                        /              \
                                staging_orders      rejected_orders
                                  |         |
                             daily_sales  customer_analytics
                                               |
                     historical snapshots -> train/evaluate -> saved model
                                                               |
                                                    customer_predictions
                                                               |
Browser -> Python chat server -> read-only database tools -------+
                   |                 |
             SQLite chat history    local Ollama (Qwen3 1.7B)
```

Initial dataset, image, dependency, and model downloads require internet access.
The chat, database, and model then run locally without a paid model API.

## Fresh installation

Commands below use **Windows PowerShell and Docker Desktop with Linux containers**.
Install Git, Docker Desktop, and [Ollama](https://ollama.com/download). Start Docker
Desktop and Ollama. No separate PostgreSQL or Python installation is needed.
On an 8 GB laptop, close unnecessary apps and run one model/pipeline task at a time.

### 1. Clone and configure

```powershell
git clone https://github.com/ambatinitheesh/retail-data-pipeline.git
cd retail-data-pipeline
Copy-Item .env.example .env
```

Edit `.env`: replace both placeholder passwords with different local passwords.
Keep `POSTGRES_USER=retail_user` and `POSTGRES_DB=retail` for these commands.
Never commit `.env`; it is ignored and excluded from Docker builds.

```powershell
docker compose config --quiet
docker compose up -d postgres
docker compose exec postgres pg_isready -U retail_user -d retail
```

Wait for “accepting connections”. Changing `.env` later does not change passwords
already stored in an existing PostgreSQL volume.

### 2. Run the pipeline

```powershell
docker compose run --rm --build pipeline
```

The runner downloads the UCI ZIP, extracts the first 10,000 numeric non-cancellation
invoice IDs with all their lines, loads raw records, transforms them, and builds
customer analytics. Extraction may take a few minutes. This is a chronological
sample, not a random sample or 10,000 individual line items.

| Output | Expected count for this sample |
| --- | ---: |
| Raw line items | 224,802 |
| Accepted line items | 223,415 |
| Rejected line items | 1,387 |
| Daily sales records | 155 |
| Identified customers | 2,856 |

Checks validate relationships rather than hardcoding these counts. Each database
stage commits only after validation. Failure returns a nonzero code and stops
later stages. Logs are saved under `logs/`.

### 3. Train and score

```powershell
docker compose run --rm pipeline python scripts/customer_training.py --snapshot-date 2011-04-01
docker compose run --rm pipeline python scripts/customer_training.py --snapshot-date 2011-05-01
docker compose run --rm pipeline python scripts/train_customer_model.py
```

Training prints `artifacts/<run-id>/customer_purchase_model.joblib`. Replace the
placeholder below with **your printed run ID**:

```powershell
docker compose run --rm pipeline python scripts/score_customers.py --model-run-id YOUR_RUN_ID
```

April's features and next-30-day outcomes train logistic regression; May is the
**development evaluation**. Features are order count, spend in pence, recency, and
observed customer age. The saved model scores the June 17 snapshot. The default
four-stage pipeline does not automatically retrain or rescore the model.

Our recorded run scored 2,856 customers and predicted 535 buyers at threshold 0.50.
Scored customers, predicted buyers, and summed probabilities are different metrics.
Predictions are estimates, not confirmed purchases. June has no complete future
outcome window in this sample for evaluating these scores.

| May metric | Baseline | Logistic regression |
| --- | ---: | ---: |
| Accuracy | 69.10% | 74.82% |
| Precision | 0% | 72.49% |
| Recall | 0% | 29.79% |
| ROC AUC | 0.5000 | 0.7061 |
| Average precision | 0.3090 | 0.5899 |

Use a later untouched evaluation window before deployment decisions. Load only
model artifacts you created or trust: joblib files can execute code when loaded.

### 4. Set up the assistant

```powershell
docker compose run --rm pipeline python scripts/setup_assistant.py
```

Enter the `.env` value of `ASSISTANT_DB_PASSWORD` at both prompts. This creates the
read-only role and grants access to the four analytics tables. Run after scoring,
when those tables exist. Re-run if a table rebuild requires refreshed grants.

In host PowerShell, outside Docker:

```powershell
ollama pull qwen3:1.7b
ollama run qwen3:1.7b "Explain a database table in one sentence."
```

Containers use `host.docker.internal:11434` to reach host Ollama. This walkthrough
is validated on Windows Docker Desktop; native Linux needs its host networking
configuration adapted.

### 5. Open the interface

```powershell
docker compose up -d --build web
```

Open **[http://localhost:8501](http://localhost:8501)**.

- **Insights:** use the summary, top-customer, and recent-sales cards for deterministic
  database answers. Typed questions use the local model to select tools. Expand
  source details to inspect the returned database values.
- **Explore SQL:** choose a table, ask a question, review the proposed query, then
  choose **Approve & run** or **Decline**. Only the exact stored and validated SQL
  executes after approval. Results appear directly as a table.
- **History:** each page load starts a new conversation. Saved chats remain in the
  sidebar. The conversation menu offers rename, JSON export, and deletion.

Try “How many customers are predicted to buy in the latest snapshot?” Or explore
`staging_orders`: “Which five countries generated the most sales? Show sales in
pounds.” Money is stored in pence; divide by 100 to display pounds.

The small LLM can misunderstand requests. Schema validation does not prove business
correctness: inspect queries and evidence. Generated SQL currently supports one
SELECT over one approved table, without joins, CTEs, or subqueries. Starter cards
are the simplest way to verify known outputs.

## Storage and everyday use

| Location | Contents |
| --- | --- |
| Docker volume `postgres_data` | PostgreSQL tables |
| `data/source/` | Downloaded workbook ZIP |
| `docker-output/` | Generated CSV and earlier SQLite outputs |
| `artifacts/<run-id>/` | Saved model and evaluation report |
| `artifacts/chats.sqlite` | Conversations, results, and SQL proposals |
| `logs/` | Pipeline execution logs |

Generated data and credentials stay out of Git. Chats survive container replacement
through the mounted `artifacts/` folder. Export individual chats in the UI. Stop
`web` before copying the SQLite database and any WAL sidecars for a complete backup.

```powershell
# Start an existing installation; keep host Ollama running.
docker compose up -d postgres web

# Rebuild after changing scripts, SQL, frontend files, or dependencies.
docker compose build pipeline assistant web
docker compose up -d web

# Read logs or stop containers while keeping data.
docker compose logs --tail 50 web
docker compose down
```

`docker compose down -v` deletes the PostgreSQL volume: do not use it for a routine
shutdown. Image rebuilds do not refresh data or retrain models.

UI and database ports bind to localhost. There are no accounts: people using the
same installation share its chats. This is not an authenticated public web service.
Database tools use a restricted role, read-only transactions, timeouts, and result
caps. The browser renders messages as text and rejects cross-origin mutations.
One worker handles chat requests to limit RAM/CPU use. Full chats are saved, but
only a short recent history is sent to the small model.

## Tests and CI

```powershell
docker compose run --rm --build -e RUN_POSTGRES_TESTS=1 -v ./tests:/app/tests:ro pipeline python -m unittest discover -s tests -v
```

The full suite contains 55 tests covering ingestion, rollback, transformations,
customer features and labels, model persistence, scoring, tool validation, SQL
approval, durable chats, and HTTP protections. PostgreSQL tests use isolated
schemas. Automated model tests simulate responses; they do not require Ollama.

[GitHub Actions](https://github.com/ambatinitheesh/retail-data-pipeline/actions)
runs offline checks, builds the image, and tests with disposable PostgreSQL. It
does not download the retail data. CI is configured; automatic deployment is not.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Docker connection failed | Start Docker Desktop and wait for its engine. |
| Database unavailable or permission denied | Start PostgreSQL, verify `.env`, and run assistant setup after scoring. |
| Ollama unavailable | Check host Ollama is running and `ollama list` contains `qwen3:1.7b`. |
| Old code or missing script | Rebuild the relevant image; `run` alone does not rebuild. |
| No predictions | Complete training and scoring using your run ID. |
| Multiple latest model runs | Specify the desired model run ID in the question. |
| Slow or invalid response | Shorten the question, use a starter card, and close memory-heavy apps. |
| Interrupted chat after restart | Resend it; interrupted work is marked for retry, not silently replayed. |

## Learn from the code

Start with `scripts/run_pipeline.py` and follow its stages. SQL is in `sql/` and
small fixtures in `tests/` demonstrate expected behavior and recovery.
`chat_server.py` connects the UI to tools; `chat_store.py` persists chats. `web/`
contains plain HTML, CSS, and JavaScript with no frontend build step.

- [Detailed pipeline guide](docs/pipeline_guide.md)
- [Data dictionary](docs/data_dictionary.md)
- [Learning path and system design](docs/learning_path.md)
- [Contributing](CONTRIBUTING.md)

## License and data attribution

Code uses the [MIT License](LICENSE). The dataset has a separate license:
Chen, D. (2015), *Online Retail*, UCI Machine Learning Repository,
[DOI: 10.24432/C5BW33](https://doi.org/10.24432/C5BW33), **CC BY 4.0**.
See the [dataset page](https://archive.ics.uci.edu/dataset/352/online+retail).
Data is downloaded at runtime, not included in Git. The derived sample selects
invoices, converts dates, adds source-row identifiers, and applies validation rules.
