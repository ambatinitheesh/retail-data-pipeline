CREATE TABLE IF NOT EXISTS customer_predictions (
    customer_id TEXT NOT NULL,
    snapshot_date DATE NOT NULL,
    model_run_id TEXT NOT NULL,

    purchase_probability DOUBLE PRECISION NOT NULL
        CHECK (purchase_probability BETWEEN 0 AND 1),

    threshold DOUBLE PRECISION NOT NULL
        CHECK (threshold BETWEEN 0 AND 1),

    predicted_purchase BOOLEAN NOT NULL,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (snapshot_date, model_run_id, customer_id),

    CHECK (
        predicted_purchase = (purchase_probability >= threshold)
    )
);