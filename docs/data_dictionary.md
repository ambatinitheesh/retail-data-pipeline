# Data dictionary and provenance

The UCI Online Retail dataset contains 541,909 invoice line items for a UK online
retailer, spanning December 2010 to December 2011. Prices are in pounds sterling.
Source: https://archive.ics.uci.edu/dataset/352/online+retail

The original release is Excel, not CSV. The preparation script converts a selected
subset to CSV without needing Excel installed.

| Field | Meaning |
| --- | --- |
| SourceRow | Row number in the original workbook, for tracing records |
| InvoiceNo | Invoice identifier; a leading C denotes cancellation |
| StockCode | Product code; preserve as text |
| Description | Product description; can be empty |
| Quantity | Item quantity; investigate zero or negative values |
| InvoiceDate | Invoice date/time, converted to ISO text; no timezone asserted |
| UnitPrice | Unit price in GBP; investigate nonpositive values |
| CustomerID | Customer identifier; preserve as text, missing values remain empty |
| Country | Customer country |

Selection: the first 10,000 distinct numeric invoice IDs in workbook row order.
The extractor scans the whole workbook and includes every row belonging to those
IDs, even if an invoice reappears later. Cancellation IDs and nonnumeric IDs are
excluded. This is not a random sample and is not representative of the entire year.
An invoice may contain many lines; 10,000 invoices therefore means more than 10,000
CSV rows. Numeric invoice IDs do not guarantee every line is a valid sale.

All original columns load as TEXT initially so ingestion does not silently clean
the source. `SourceRow` is the primary key within this single source workbook.
It is not a global event ID or a production deduplication key across files.

The downloaded ZIP is the immutable source copy. The CSV is a selected, reformatted
raw layer. Local manifests record SHA-256 hashes for reproducibility, not proof of
authenticity. Source data is licensed CC BY 4.0; credit Daqing Chen and UCI.
