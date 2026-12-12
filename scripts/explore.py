"""Execute the starter SQL queries and print their results."""
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
database = ROOT / "data/warehouse/retail.sqlite"
if not database.exists():
    raise SystemExit("Run scripts/load_raw.py first.")
with closing(sqlite3.connect(database)) as connection:
    for statement in (ROOT / "sql/01_explore.sql").read_text(encoding="utf-8").split(";"):
        cursor = connection.execute(statement)
        if cursor.description:
            print(" | ".join(column[0] for column in cursor.description))
            for row in cursor:
                print(" | ".join(str(value) for value in row))
            print()
