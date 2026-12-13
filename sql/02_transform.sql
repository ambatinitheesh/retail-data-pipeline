-- Rebuild all transformation tables together.
-- Run through scripts/transform.py, which checks results and commits or rolls back.
BEGIN TRANSACTION;

DROP TABLE IF EXISTS daily_sales;
DROP TABLE IF EXISTS staging_orders;
DROP TABLE IF EXISTS rejected_orders;
DROP TABLE IF EXISTS temp.validated_orders;


-- 1. Validate the source values before accepting their numeric conversions.
-- SQLite CAST alone is permissive: CAST('abc' AS INTEGER) returns 0.
CREATE TEMP TABLE validated_orders AS
WITH normalized AS (
    SELECT
        *,
        TRIM(COALESCE(Quantity, '')) AS quantity_text,
        TRIM(COALESCE(UnitPrice, '')) AS price_text
    FROM raw_orders
)
SELECT
    *,
    CASE
        -- Quantity must contain only digits and be positive.
        WHEN quantity_text = ''
             OR quantity_text GLOB '*[^0-9]*'
             OR CAST(quantity_text AS INTEGER) <= 0
        THEN 'Quantity must be a positive whole number'

        -- Price must contain digits and at most one decimal point.
        -- This rule expects ordinary decimal notation, not scientific notation.
        WHEN price_text = ''
             OR price_text NOT GLOB '*[0-9]*'
             OR price_text GLOB '*[^0-9.]*'
             OR LENGTH(price_text)
                - LENGTH(REPLACE(price_text, '.', '')) > 1
             OR CAST(price_text AS REAL) <= 0
        THEN 'Unit price must be a positive number'

        -- Reject fractional pennies.
        -- The small tolerance handles floating-point conversion noise.
        WHEN ABS(
            CAST(price_text AS REAL) * 100
            - ROUND(CAST(price_text AS REAL) * 100)
        ) > 0.000001
        THEN 'Unit price contains fractional pence'

        -- Require a valid ISO timestamp that survives normalization.
        WHEN InvoiceDate IS NULL
             OR STRFTIME(
                 '%Y-%m-%d %H:%M:%S',
                 JULIANDAY(InvoiceDate)
             ) IS NULL
             OR STRFTIME(
                 '%Y-%m-%d %H:%M:%S',
                 JULIANDAY(InvoiceDate)
             ) != InvoiceDate
        THEN 'Invalid invoice date'

        ELSE NULL
    END AS rejection_reason
FROM normalized;


-- 2. Keep rejected rows and the first rule each row failed.
CREATE TABLE rejected_orders AS
SELECT
    SourceRow,
    InvoiceNo,
    StockCode,
    Description,
    Quantity,
    InvoiceDate,
    UnitPrice,
    CustomerID,
    Country,
    rejection_reason
FROM validated_orders
WHERE rejection_reason IS NOT NULL;


-- 3. Create a typed table for valid sales.
CREATE TABLE staging_orders (
    source_row INTEGER PRIMARY KEY,
    invoice_no TEXT,
    stock_code TEXT,
    description TEXT,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    invoice_date TEXT NOT NULL,
    sale_date TEXT NOT NULL,
    unit_price_pence INTEGER NOT NULL CHECK (unit_price_pence > 0),
    customer_id TEXT,
    country TEXT
);

INSERT INTO staging_orders
SELECT
    SourceRow,
    InvoiceNo,
    StockCode,
    Description,
    CAST(quantity_text AS INTEGER),
    InvoiceDate,
    DATE(InvoiceDate),
    CAST(ROUND(CAST(price_text AS REAL) * 100) AS INTEGER),
    NULLIF(TRIM(CustomerID), ''),
    Country
FROM validated_orders
WHERE rejection_reason IS NULL;


-- 4. Aggregate valid line items into daily sales.
CREATE TABLE daily_sales AS
SELECT
    sale_date,
    COUNT(DISTINCT invoice_no) AS order_count,
    COUNT(*) AS line_item_count,
    SUM(quantity) AS units_sold,
    SUM(quantity * unit_price_pence) AS gross_sales_pence
FROM staging_orders
GROUP BY sale_date;


DROP TABLE temp.validated_orders;

-- The Python runner commits only after its automated checks pass.


-- 5. Inspect row-count balance (the runner also checks individual SourceRow IDs).
SELECT
    (SELECT COUNT(*) FROM raw_orders) AS raw_rows,
    (SELECT COUNT(*) FROM staging_orders) AS accepted_rows,
    (SELECT COUNT(*) FROM rejected_orders) AS rejected_rows,
    (SELECT COUNT(*) FROM raw_orders)
        - (SELECT COUNT(*) FROM staging_orders)
        - (SELECT COUNT(*) FROM rejected_orders) AS unaccounted_rows;


-- 6. Understand why rows were rejected.
SELECT
    rejection_reason,
    COUNT(*) AS rejected_rows
FROM rejected_orders
GROUP BY rejection_reason
ORDER BY rejected_rows DESC;


-- 7. Display sales in pounds.
-- The stored totals remain exact integer pence.
SELECT
    sale_date,
    order_count,
    units_sold,
    gross_sales_pence,
    ROUND(gross_sales_pence / 100.0, 2) AS gross_sales_gbp
FROM daily_sales
ORDER BY sale_date;
