-- Python manages the transaction.
-- Do not add BEGIN or COMMIT here.

-- Prevent staging data from changing during this calculation.
LOCK TABLE staging_orders IN SHARE MODE;


CREATE TABLE IF NOT EXISTS customer_analytics (
    customer_id TEXT PRIMARY KEY,
    snapshot_date DATE NOT NULL,

    order_count BIGINT NOT NULL CHECK (order_count > 0),
    line_item_count BIGINT NOT NULL CHECK (line_item_count > 0),
    units_purchased BIGINT NOT NULL CHECK (units_purchased > 0),

    total_spend_pence NUMERIC(30, 0) NOT NULL
        CHECK (total_spend_pence > 0),

    average_order_value_pence NUMERIC(30, 2) NOT NULL
        CHECK (average_order_value_pence > 0),

    first_purchase_date DATE NOT NULL,
    last_purchase_date DATE NOT NULL,

    recency_days INTEGER NOT NULL CHECK (recency_days >= 0),

    observed_customer_age_days INTEGER NOT NULL
        CHECK (observed_customer_age_days >= 0),

    is_repeat_customer BOOLEAN NOT NULL,

    CHECK (first_purchase_date <= last_purchase_date),
    CHECK (last_purchase_date < snapshot_date)
);


TRUNCATE TABLE customer_analytics;


WITH snapshot AS (
    SELECT MAX(sale_date) + 1 AS snapshot_date
    FROM staging_orders
),
customer_totals AS (
    SELECT
        customer_id,
        COUNT(DISTINCT invoice_no) AS order_count,
        COUNT(*) AS line_item_count,
        SUM(quantity) AS units_purchased,
        SUM(quantity::NUMERIC * unit_price_pence)
            AS total_spend_pence,
        MIN(sale_date) AS first_purchase_date,
        MAX(sale_date) AS last_purchase_date
    FROM staging_orders
    WHERE customer_id IS NOT NULL
    GROUP BY customer_id
)
INSERT INTO customer_analytics (
    customer_id,
    snapshot_date,
    order_count,
    line_item_count,
    units_purchased,
    total_spend_pence,
    average_order_value_pence,
    first_purchase_date,
    last_purchase_date,
    recency_days,
    observed_customer_age_days,
    is_repeat_customer
)
SELECT
    c.customer_id,
    s.snapshot_date,
    c.order_count,
    c.line_item_count,
    c.units_purchased,
    c.total_spend_pence,
    ROUND(c.total_spend_pence / c.order_count, 2),
    c.first_purchase_date,
    c.last_purchase_date,
    s.snapshot_date - c.last_purchase_date,
    s.snapshot_date - c.first_purchase_date,
    c.order_count >= 2
FROM customer_totals AS c
CROSS JOIN snapshot AS s;