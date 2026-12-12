# Learning path and system design

Current flow:

```text
UCI workbook ZIP -> Python extraction -> CSV -> Python loader -> SQLite -> SQL
```

We add one architectural concern at a time. System design begins with assumptions,
failure behavior, and measurable limits, not a large number of services.

| Stage | Build | Design question |
| --- | --- | --- |
| 1: current | Raw extraction, local SQL, Git | What is one record? Can we trace it and safely rerun? |
| 2 | Typed staging, reject records, sales summaries | Which rules define valid sales? How do we reconcile counts? |
| 3 | Full Python environment, PostgreSQL and Docker | How do data survive container replacement? |
| 4 | SQL models with dbt | How do dependencies and quality checks work? |
| 5 | Airflow batch scheduling | What should retry, and how do we backfill a missed day? |
| 6 | Kafka producer and consumer | How do offsets, duplicates, and consumer lag affect recovery? |
| 7 | Spark batch and streaming, larger generated data | Where is the bottleneck? What changes when work is partitioned? |
| 8 | Dashboard, then repeat-purchase model | How do we define metrics and avoid future-data leakage? |
| 9 | Read-only analytics agent | Which tools may it call, and how do we evaluate its answers? |
| 10 | AWS version | How do storage, compute, permissions, cost, and recovery change? |

On 8 GB RAM, run only the services required for the current lesson. Do not start
Kafka, Spark, Airflow, PostgreSQL, and an ML environment together. Measure resource
use before increasing input sizes. The initial full workbook is modest enough to
process locally; this is not a distributed-scale demonstration yet.

## Failure drills for the current stage

- Load the same CSV twice: row counts should stay unchanged.
- Try a malformed CSV in a temporary test folder: the previous table should survive.
- Request more invoices than exist: the previous CSV should survive.
- Delete only the generated database after closing its connections, then rebuild it
  from the raw CSV. Never delete the source archive as part of a recovery exercise.

The CSV is replaced atomically after successful extraction. The SQLite table is
replaced within one transaction. These protect against partial data publication;
they are not high availability. The manifest is a separate write, and concurrent
pipeline runs are not supported at this stage. A full refresh is simple but becomes
expensive at scale; incremental loading is a later lesson.

## Later AWS direction

Start with S3 for raw and processed files, then consider Glue/Athena for a small
analytics exercise. Learn IAM, budgets, logs, and infrastructure as code alongside
the migration. Evaluate managed orchestration and streaming only after understanding
the local equivalents and checking current service costs. Cloud resources will not
be created during the local stages.

GitHub Actions initially runs local logic tests without downloading the dataset.
Later CI can test SQL models and build a Docker image. CD starts only after we have
a concrete deployment environment, credentials, and rollback plan.
