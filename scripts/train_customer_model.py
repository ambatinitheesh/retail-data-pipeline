from datetime import date
import warnings
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import psycopg
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


TRAIN_DATE = date(2011, 4, 1)
EVALUATION_DATE = date(2011, 5, 1)
ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "artifacts"
THRESHOLD = 0.50

FEATURES = (
    "order_count",
    "total_spend_pence",
    "recency_days",
    "observed_customer_age_days",
)


def load_snapshot(connection, snapshot_date):
    rows = connection.execute(
        """
        SELECT
            order_count,
            total_spend_pence,
            recency_days,
            observed_customer_age_days,
            purchased_next_30_days
        FROM customer_training
        WHERE snapshot_date = %s
        ORDER BY customer_id;
        """,
        (snapshot_date,),
    ).fetchall()

    if not rows:
        raise ValueError(f"No training data for {snapshot_date}")

    # X contains customer features; y contains the known outcome.
    X = np.array(
        [[float(value) for value in row[:4]] for row in rows],
        dtype=float,
    )
    y = np.array([row[4] for row in rows], dtype=int)

    if not np.isfinite(X).all():
        raise ValueError(f"Invalid feature values for {snapshot_date}")

    if set(np.unique(y)) != {0, 1}:
        raise ValueError(
            f"Snapshot {snapshot_date} must contain both outcome classes"
        )

    return X, y


def build_model():
    return Pipeline(
        [
            ("scale", StandardScaler()),
            (
                "classifier",
                LogisticRegression(
                    solver="lbfgs",
                    max_iter=2000,
                ),
            ),
        ]
    )


def report_metrics(name, actual, probabilities):
    predicted = (probabilities >= THRESHOLD).astype(int)

    tn, fp, fn, tp = confusion_matrix(
        actual, predicted, labels=[0, 1]
    ).ravel()

    metrics = {
        "accuracy": float(accuracy_score(actual, predicted)),
        "precision": float(
            precision_score(actual, predicted, zero_division=0)
        ),
        "recall": float(
            recall_score(actual, predicted, zero_division=0)
        ),
        "roc_auc": float(roc_auc_score(actual, probabilities)),
        "average_precision": float(
            average_precision_score(actual, probabilities)
        ),
        "confusion_matrix": {
            "true_negatives": int(tn),
            "false_positives": int(fp),
            "false_negatives": int(fn),
            "true_positives": int(tp),
        },
    }

    print(f"\n{name}")

    for metric in (
        "accuracy",
        "precision",
        "recall",
        "roc_auc",
        "average_precision",
    ):
        print(f"{metric}: {metrics[metric]:.4f}")

    print("Confusion matrix:")
    for label, count in metrics["confusion_matrix"].items():
        print(f"  {label}: {count}")

    return metrics

def save_experiment(model, report, artifact_dir=ARTIFACT_DIR):
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "_"
        + uuid4().hex[:8]
    )

    run_dir = Path(artifact_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    model_path = run_dir / "customer_purchase_model.joblib"
    report_path = run_dir / "customer_purchase_report.json"

    # Save the complete fitted pipeline: scaler and classifier.
    joblib.dump(model, model_path)

    saved_report = {
        **report,
        "run_id": run_id,
        "model_file": model_path.name,
    }

    # Write the report after successfully saving the model.
    report_path.write_text(
        json.dumps(saved_report, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )

    print(f"\nSaved model: {model_path}")
    print(f"Saved report: {report_path}")

    return run_dir

def main():
    print(f"scikit-learn version: {sklearn.__version__}")

    with psycopg.connect(connect_timeout=10) as connection:
        # Read both snapshots from one consistent database view.
        connection.execute(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        )
        X_train, y_train = load_snapshot(connection, TRAIN_DATE)
        X_evaluation, y_evaluation = load_snapshot(
            connection, EVALUATION_DATE
        )

    print(
        f"Training: {TRAIN_DATE}, {len(y_train):,} customers, "
        f"purchase rate {y_train.mean():.2%}"
    )
    print(
        f"Evaluation: {EVALUATION_DATE}, "
        f"{len(y_evaluation):,} customers, "
        f"purchase rate {y_evaluation.mean():.2%}"
    )
    print(f"Features: {', '.join(FEATURES)}")

    # Baseline: give everyone April's purchase probability.
    # Since that probability is below 50%, it predicts no purchase.
    baseline_probabilities = np.full(
        len(y_evaluation),
        y_train.mean(),
        dtype=float,
    )

    baseline_metrics = report_metrics(
        "BASELINE — same probability for every customer",
        y_evaluation,
        baseline_probabilities,
    )

    model = build_model()

    # Treat failure to converge as an error rather than silently
    # reporting a potentially unfinished model.
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(X_train, y_train)

    # Column 1 is the probability of class 1: a future purchase.
    model_probabilities = model.predict_proba(X_evaluation)[:, 1]

    model_metrics = report_metrics(
        "LOGISTIC REGRESSION — evaluated on May",
        y_evaluation,
        model_probabilities,
    )
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "training_snapshot": TRAIN_DATE.isoformat(),
        "evaluation_snapshot": EVALUATION_DATE.isoformat(),
        "evaluation_role": "development",
        "target": "purchased_next_30_days",
        "features": list(FEATURES),
        "threshold": THRESHOLD,
        "versions": {
            "scikit_learn": sklearn.__version__,
            "numpy": np.__version__,
            "joblib": joblib.__version__,
        },
        "training_customers": len(y_train),
        "evaluation_customers": len(y_evaluation),
        "training_purchase_rate": float(y_train.mean()),
        "evaluation_purchase_rate": float(y_evaluation.mean()),
        "baseline_metrics": baseline_metrics,
        "model_metrics": model_metrics,
    }

    save_experiment(model, report)

    print("\nTraining and evaluation completed.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"Model training failed: {error}") from error
