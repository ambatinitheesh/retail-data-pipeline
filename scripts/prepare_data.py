"""Download UCI's workbook and extract complete invoices using only Python's stdlib."""
import argparse
import csv
import hashlib
import io
import json
import os
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
URL = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
HEADERS = ["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice", "CustomerID", "Country"]
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def workbook_rows(archive):
    with zipfile.ZipFile(archive) as outer:
        workbook = outer.read("Online Retail.xlsx")
    with zipfile.ZipFile(io.BytesIO(workbook)) as book:
        strings = []
        with book.open("xl/sharedStrings.xml") as stream:
            for _, element in ET.iterparse(stream, events=("end",)):
                if element.tag == NS + "si":
                    strings.append("".join(t.text or "" for t in element.iter(NS + "t")))
                    element.clear()
        with book.open("xl/worksheets/sheet1.xml") as stream:
            for _, element in ET.iterparse(stream, events=("end",)):
                if element.tag != NS + "row":
                    continue
                values = [""] * 8
                for cell in element.findall(NS + "c"):
                    column = "".join(c for c in cell.attrib["r"] if c.isalpha())
                    if column not in "ABCDEFGH" or len(column) != 1:
                        continue
                    value = cell.findtext(NS + "v", default="")
                    if cell.get("t") == "s" and value:
                        value = strings[int(value)]
                    elif cell.get("t") == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(NS + "t"))
                    values[ord(column) - ord("A")] = value
                source_row = int(element.attrib["r"])
                element.clear()
                if source_row == 1:
                    if values != HEADERS:
                        raise ValueError(f"Unexpected workbook columns: {values}")
                    continue
                if values[4]:
                    values[4] = (datetime(1899, 12, 30) + timedelta(days=float(values[4]))).isoformat(sep=" ", timespec="seconds")
                yield source_row, values


def write_sample(rows, destination, count):
    """Select first N non-cancellation invoices; scan all rows to keep invoices whole."""
    if count < 1:
        raise ValueError("Invoice count must be positive")
    selected = set()
    total = 0
    temp = destination.with_suffix(".csv.tmp")
    try:
        with temp.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["SourceRow", *HEADERS])
            for source_row, values in rows:
                invoice = values[0]
                if invoice.isdigit() and len(selected) < count:
                    selected.add(invoice)
                if invoice in selected:
                    writer.writerow([source_row, *values])
                    total += 1
        if len(selected) != count:
            raise ValueError(f"Requested {count} invoices; found {len(selected)}")
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return {"invoices": len(selected), "line_items": total}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--invoices", type=int, default=10000)
    args = parser.parse_args()
    if args.invoices < 1:
        parser.error("--invoices must be positive")
    source = ROOT / "data/source/online-retail.zip"
    target = ROOT / "data/raw/orders_10000.csv"
    source.parent.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        temporary = source.with_suffix(".zip.tmp")
        try:
            with urllib.request.urlopen(URL, timeout=120) as response, temporary.open("wb") as output:
                import shutil
                shutil.copyfileobj(response, output)
            with zipfile.ZipFile(temporary) as archive:
                if archive.testzip() is not None:
                    raise ValueError("Downloaded archive failed integrity check")
            os.replace(temporary, source)
        finally:
            temporary.unlink(missing_ok=True)
    target = target.with_name(f"orders_{args.invoices}.csv")
    result = write_sample(workbook_rows(source), target, args.invoices)
    result.update(source_url=URL, source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(), csv_sha256=hashlib.sha256(target.read_bytes()).hexdigest(), selection="First N numeric (non-cancellation) invoice IDs in source order; all their rows retained", csv=str(target.relative_to(ROOT)))
    target.with_suffix(".manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
