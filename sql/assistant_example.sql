SELECT
    country,
    COUNT(DISTINCT invoice_no) AS orders,
    SUM(quantity) AS units,
    SUM(quantity * 1.0 * unit_price_pence) AS sales_pence
FROM staging_orders
GROUP BY country
ORDER BY sales_pence DESC
LIMIT 10;