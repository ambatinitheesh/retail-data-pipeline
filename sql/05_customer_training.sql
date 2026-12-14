-- The Python runner creates training_parameters before running this file.
-- Python also controls the transaction.

LOCK TABLE staging_orders IN SHARE MODE;

CREATE TABLE IF NOT EXISTS customer_training (
    snapshot_date DATE NOT NULL,
    customer_id TEXT NOT NULL,
    order_count BIGINT NOT NULL CHECK (order_count > 0),
    total_spend_pence NUMERIC(30, 0) NOT NULL
        CHECK (total_spend_pence > 0),
    recency_days INTEGER NOT NULL CHECK (recency_days > 0),
    observed_customer_age_days INTEGER NOT NULL
        CHECK (observed_customer_age_days >= recency_days),
    purchased_next_30_days INTEGER NOT NULL
        CHECK (purchased_next_30_days IN (0, 1)),

    PRIMARY KEY (snapshot_date, customer_id)
);

-- Replace only the requested snapshot.
-- Other snapshots, if present, remain available.
DELETE FROM customer_training
WHERE snapshot_date = (
    SELECT snapshot_date FROM training_parameters
);

WITH past_purchases AS (
    SELECT
        p.snapshot_date,
        s.customer_id,
        COUNT(DISTINCT s.invoice_no) AS order_count,
        SUM(s.quantity::NUMERIC * s.unit_price_pence)
            AS total_spend_pence,
        p.snapshot_date - MAX(s.sale_date) AS recency_days,
        p.snapshot_date - MIN(s.sale_date)
            AS observed_customer_age_days
    FROM staging_orders AS s
    CROSS JOIN training_parameters AS p
    WHERE s.customer_id IS NOT NULL
      AND s.sale_date < p.snapshot_date
    GROUP BY p.snapshot_date, s.customer_id
),
future_buyers AS (
    SELECT DISTINCT s.customer_id
    FROM staging_orders AS s
    CROSS JOIN training_parameters AS p
    WHERE s.customer_id IS NOT NULL
      AND s.sale_date >= p.snapshot_date
      AND s.sale_date < p.snapshot_date + 30
)
INSERT INTO customer_training (
    snapshot_date,
    customer_id,
    order_count,
    total_spend_pence,
    recency_days,
    observed_customer_age_days,
    purchased_next_30_days
)
SELECT
    h.snapshot_date,
    h.customer_id,
    h.order_count,
    h.total_spend_pence,
    h.recency_days,
    h.observed_customer_age_days,
    CASE WHEN f.customer_id IS NOT NULL THEN 1 ELSE 0 END
FROM past_purchases AS h
LEFT JOIN future_buyers AS f
    ON h.customer_id = f.customer_id;