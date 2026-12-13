-- Parse source text safely.
CREATE TEMP VIEW parsed_orders AS
SELECT
    r.*,

    CASE
        WHEN TRIM(quantity) ~ '^[0-9]+$'
             AND pg_input_is_valid(TRIM(quantity), 'integer')
        THEN CAST(TRIM(quantity) AS INTEGER)
    END AS parsed_quantity,

    CASE
        WHEN TRIM(unit_price) ~ '^([0-9]+([.][0-9]*)?|[.][0-9]+)$'
             AND pg_input_is_valid(TRIM(unit_price), 'numeric')
        THEN CAST(TRIM(unit_price) AS NUMERIC)
    END AS parsed_price,

    CASE
        WHEN invoice_date ~
             '^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$'
             AND pg_input_is_valid(invoice_date, 'timestamp')
        THEN CAST(invoice_date AS TIMESTAMP)
    END AS parsed_invoice_date

FROM raw_orders AS r;


-- Assign each rejected row its first rejection reason.
CREATE TEMP VIEW validated_orders AS
SELECT
    p.*,

    CASE
        WHEN parsed_quantity IS NULL OR parsed_quantity <= 0
        THEN 'Quantity must be a positive whole number'

        WHEN parsed_price IS NULL OR parsed_price <= 0
        THEN 'Unit price must be a positive number'

        WHEN ABS(
            parsed_price * 100 - ROUND(parsed_price * 100)
        ) > 0.000001
        THEN 'Unit price contains fractional pence'

        WHEN parsed_invoice_date IS NULL
        THEN 'Invalid invoice date'

        ELSE NULL
    END AS rejection_reason

FROM parsed_orders AS p;


CREATE TABLE IF NOT EXISTS staging_orders (
    source_row INTEGER PRIMARY KEY,
    invoice_no TEXT NOT NULL,
    stock_code TEXT,
    description TEXT,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    invoice_date TIMESTAMP NOT NULL,
    sale_date DATE NOT NULL,
    unit_price_pence BIGINT NOT NULL CHECK (unit_price_pence > 0),
    customer_id TEXT,
    country TEXT
);

CREATE TABLE IF NOT EXISTS rejected_orders (
    source_row INTEGER PRIMARY KEY,
    invoice_no TEXT,
    stock_code TEXT,
    description TEXT,
    quantity TEXT,
    invoice_date TEXT,
    unit_price TEXT,
    customer_id TEXT,
    country TEXT,
    rejection_reason TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_sales (
    sale_date DATE PRIMARY KEY,
    order_count BIGINT NOT NULL,
    line_item_count BIGINT NOT NULL,
    units_sold BIGINT NOT NULL,
    gross_sales_pence NUMERIC(30, 0) NOT NULL
);


-- Full refresh, protected by the Python-managed transaction.
TRUNCATE TABLE daily_sales, staging_orders, rejected_orders;


INSERT INTO staging_orders (
    source_row, invoice_no, stock_code, description,
    quantity, invoice_date, sale_date,
    unit_price_pence, customer_id, country
)
SELECT
    source_row,
    invoice_no,
    stock_code,
    description,
    parsed_quantity,
    parsed_invoice_date,
    CAST(parsed_invoice_date AS DATE),
    CAST(ROUND(parsed_price * 100) AS BIGINT),
    NULLIF(TRIM(customer_id), ''),
    country
FROM validated_orders
WHERE rejection_reason IS NULL;


INSERT INTO rejected_orders (
    source_row, invoice_no, stock_code, description,
    quantity, invoice_date, unit_price,
    customer_id, country, rejection_reason
)
SELECT
    source_row,
    invoice_no,
    stock_code,
    description,
    quantity,
    invoice_date,
    unit_price,
    customer_id,
    country,
    rejection_reason
FROM validated_orders
WHERE rejection_reason IS NOT NULL;


INSERT INTO daily_sales (
    sale_date, order_count, line_item_count,
    units_sold, gross_sales_pence
)
SELECT
    sale_date,
    COUNT(DISTINCT invoice_no),
    COUNT(*),
    SUM(quantity),
    SUM(quantity::NUMERIC * unit_price_pence)
FROM staging_orders
GROUP BY sale_date;