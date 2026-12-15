# Learning path and system design

The first project now covers ingestion, analytics, ML, and a local browser assistant.
Reproduce the README before adding more services.

| Completed lesson | Design question |
| --- | --- |
| Extraction and source-row identifiers | Can we trace every record? |
| Staging, rejects, and sales summaries | Where did every raw row go? |
| PostgreSQL transactions and Docker volumes | What survives a failure or restart? |
| Runner and GitHub Actions | Which failures stop dependent work? |
| Customer snapshots and model evaluation | What was known at prediction time? |
| Model artifacts and scoring | Which model produced a score? |
| Read-only tools and reviewed SQL | What evidence supports the answer? |
| Persistent chats | What state belongs on the server? |

## Failure drills

- Re-run ingestion and transformation: results should remain consistent.
- Study rollback tests with malformed input and failed validation.
- Stop Ollama and ask a typed question: no invented database answer should appear.
- Decline a SQL proposal: the analytical query must not run.
- Restart the web container: chats remain and interrupted work is marked for retry.
- Compare scored customers with predicted buyers and inspect currency units.

Transactions prevent partial publication within a stage. The full pipeline is
not one transaction, and concurrent refreshes are unsupported. Full refreshes
become expensive as data grows. This is not a highly available distributed system.

## Next projects

1. Incremental ingestion: batches, retry handling, and duplicate prevention.
2. dbt: SQL dependencies, documentation, and data tests.
3. Airflow: schedules, retries, and backfills.
4. Kafka: producer/consumer exercise, lag, replay, and offsets.
5. Spark: larger workloads that justify partitioning.
6. AWS: a small batch workflow with IAM, budgets, logs, and recovery.

On 8 GB RAM, run only the services needed for the lesson. Measure CPU, RAM, query
duration, and input size before choosing a larger architecture. Check cloud costs
when beginning the AWS project.

For ML, reserve a later untouched evaluation window and examine calibration and
precision/recall tradeoffs. For the assistant, create a fixed question-and-expected-
result set before expanding its tools. CI is present; CD needs a deployment target
and a rollback plan.
