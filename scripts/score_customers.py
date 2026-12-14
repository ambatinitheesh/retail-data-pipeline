import argparse
import json
from datetime import date
from pathlib import Path

import joblib
import numpy as np
import psycopg
import sklearn

from customer_analytics import validate as validate_analytics


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "artifacts"
SQL_PATH = ROOT / "sql/06_customer_predictions.sql"

FEATURES = [
    "order_count",
    "total_spend_pence",
    "recency_days",
    "observed_customer_age_days",
]


def load_model(run_id):
    # Accept a directory name, not an arbitrary path.
    if (
        not run_id
        or run_id in {".", ".."}
        or "/" in run_id
        or "\\" in run_id
    ):
        raise ValueError("Use the model run folder name only")

    run_dir = ARTIFACT_DIR / run_id

    report = json.loads(
        (run_dir / "customer_purchase_report.json")
        .read_text(encoding="utf-8")
    )

    if report["run_id"] != run_id:
        raise ValueError("Report run ID does not match the folder")

    if report["features"] != FEATURES:
        raise ValueError("Model feature names or order do not match")

    if report["target"] != "purchased_next_30_days":
        raise ValueError("Unexpected model target")

    if report["versions"]["scikit_learn"] != sklearn.__version__:
        raise ValueError(
            "Use the same scikit-learn version used for training"
        )

    threshold = float(report["threshold"])

    if not np.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("Invalid threshold in model report")

    # Load only the model artifact you created yourself.
    model = joblib.load(
        run_dir / "customer_purchase_model.joblib"
    )

    if list(model.classes_) != [0, 1]:
        raise ValueError("Expected model classes [0, 1]")

    if model.n_features_in_ != len(FEATURES):
        raise ValueError("Unexpected number of model features")

    return model, report, threshold

def validate_predictions(cursor, snapshot_date, run_id, records):
    cursor.execute(
        """
        SELECT
            customer_id,
            snapshot_date,
            model_run_id,
            purchase_probability,
            threshold,
            predicted_purchase
        FROM customer_predictions
        WHERE snapshot_date = %s
          AND model_run_id = %s;
        """,
        (snapshot_date, run_id),
    )

    if set(cursor.fetchall()) != set(records):
        raise ValueError("Saved predictions do not match output")
    
def main(run_id):
    model, report, threshold = load_model(run_id)

    with psycopg.connect(connect_timeout=10) as connection:
        with connection.cursor() as cursor:
            # Keep the source tables stable while validating and scoring.
            cursor.execute("LOCK TABLE staging_orders IN SHARE MODE")
            cursor.execute(
                "LOCK TABLE customer_analytics IN SHARE MODE"
            )

            # Reuse the existing checks to catch stale or incorrect analytics.
            validate_analytics(cursor)

            cursor.execute("""
                SELECT
                    customer_id,
                    snapshot_date,
                    order_count,
                    total_spend_pence,
                    recency_days,
                    observed_customer_age_days
                FROM customer_analytics
                ORDER BY customer_id;
            """)

            rows = cursor.fetchall()

            if not rows:
                raise ValueError("No customers available for scoring")

            snapshot_dates = {row[1] for row in rows}

            if len(snapshot_dates) != 1:
                raise ValueError("Expected one analytics snapshot date")

            snapshot_date = snapshot_dates.pop()

            if snapshot_date <= date.fromisoformat(
                report["evaluation_snapshot"]
            ):
                raise ValueError(
                    "Scoring snapshot must be after the evaluation snapshot"
                )

            X = np.array(
                [
                    [float(value) for value in row[2:]]
                    for row in rows
                ],
                dtype=float,
            )

            if not np.isfinite(X).all():
                raise ValueError("Features contain invalid numbers")

            probabilities = model.predict_proba(X)[:, 1]

            if (
                not np.isfinite(probabilities).all()
                or (probabilities < 0).any()
                or (probabilities > 1).any()
            ):
                raise ValueError("Model returned invalid probabilities")

            records = [
                (
                    row[0],
                    snapshot_date,
                    run_id,
                    float(probability),
                    threshold,
                    bool(probability >= threshold),
                )
                for row, probability in zip(rows, probabilities)
            ]

            cursor.execute(SQL_PATH.read_text(encoding="utf-8"))

            # Serialize writes so concurrent scoring runs cannot interfere.
            cursor.execute(
                "LOCK TABLE customer_predictions IN EXCLUSIVE MODE"
            )

            # Replace this snapshot/model combination only.
            cursor.execute(
                """
                DELETE FROM customer_predictions
                WHERE snapshot_date = %s
                  AND model_run_id = %s;
                """,
                (snapshot_date, run_id),
            )

            cursor.executemany(
                """
                INSERT INTO customer_predictions (
                    customer_id,
                    snapshot_date,
                    model_run_id,
                    purchase_probability,
                    threshold,
                    predicted_purchase
                )
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                records,
            )

            # Verify the stored records match the generated predictions.
            validate_predictions(
                cursor, snapshot_date, run_id, records
            )

    positive_count = sum(record[5] for record in records)

    print(
        f"COMMITTED: {len(records):,} customer predictions, "
        f"snapshot {snapshot_date}, model {run_id}, "
        f"{positive_count:,} predicted purchases "
        f"at threshold {threshold:.2f}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-run-id", required=True)
    args = parser.parse_args()

    try:
        main(args.model_run_id)
    except Exception as error:
        raise SystemExit(
            f"Customer scoring failed: {error}"
        ) from error