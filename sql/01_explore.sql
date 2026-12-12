-- Run against data/warehouse/retail.sqlite. These queries use SQLite syntax.
SELECT COUNT(*) AS line_items, COUNT(DISTINCT InvoiceNo) AS invoices
FROM raw_orders;

SELECT MIN(InvoiceDate) AS earliest, MAX(InvoiceDate) AS latest
FROM raw_orders;

-- Investigate these before defining what counts as a valid sale.
SELECT
    SUM(CASE WHEN CustomerID = '' THEN 1 ELSE 0 END) AS missing_customer,
    SUM(CASE WHEN CAST(Quantity AS INTEGER) <= 0 THEN 1 ELSE 0 END) AS nonpositive_quantity,
    SUM(CASE WHEN CAST(UnitPrice AS REAL) <= 0 THEN 1 ELSE 0 END) AS nonpositive_price
FROM raw_orders;

-- Your exercises:
-- 1. Find the top five countries by distinct invoice count.
-- 2. Find invoices with more than 50 line items.
-- 3. Define valid sales, then calculate daily gross sales in GBP.
--    Consider integer pence or decimal arithmetic for money in the next stage.
-- 4. Explain why COUNT(*) is not an order count.
