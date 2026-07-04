"""Generate a synthetic *legacy* retail source in SQLite, plus its catalog.

The schema deliberately includes the traps a real Oracle/Teradata migration
hits: a blank-padded CHAR region code, an Oracle-style DATE that carries a time
component, and NUMBER(p,2) money columns. This is the "before" system a
migration starts from.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .logging_setup import get_logger

log = get_logger()

REGIONS = ["WEST", "EAST", "NORTH", "SOUTH", "CENTR"]  # padded to CHAR(5)
STATUSES = ["NEW", "PAID", "SHIPPED", "CANCELLED", "REFUNDED"]
CATEGORIES = ["Electronics", "Home", "Grocery", "Apparel", "Toys"]

CATALOG_YAML = """\
# Legacy retail source catalog (Oracle-style types).
tables:
  - name: customers
    columns:
      - name: customer_id
        type: NUMBER(10,0)
        pk: true
        nullable: false
      - name: name
        type: VARCHAR2(80)
      - name: email
        type: VARCHAR2(120)
      - name: region
        type: CHAR(5)
      - name: signup_ts
        type: DATE
      - name: is_active
        type: NUMBER(1,0)
  - name: products
    columns:
      - name: product_id
        type: NUMBER(10,0)
        pk: true
        nullable: false
      - name: sku
        type: VARCHAR2(20)
      - name: name
        type: VARCHAR2(120)
      - name: price
        type: NUMBER(10,2)
      - name: category
        type: VARCHAR2(40)
  - name: orders
    value_column: amount
    columns:
      - name: order_id
        type: NUMBER(12,0)
        pk: true
        nullable: false
      - name: customer_id
        type: NUMBER(10,0)
      - name: order_ts
        type: DATE
      - name: status
        type: VARCHAR2(15)
      - name: amount
        type: NUMBER(12,2)
  - name: order_items
    columns:
      - name: order_id
        type: NUMBER(12,0)
        pk: true
        nullable: false
      - name: line_no
        type: NUMBER(4,0)
        pk: true
        nullable: false
      - name: product_id
        type: NUMBER(10,0)
      - name: qty
        type: NUMBER(6,0)
      - name: unit_price
        type: NUMBER(10,2)
"""

_DDL = """
CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, email TEXT,
                        region TEXT, signup_ts TEXT, is_active INTEGER);
CREATE TABLE products (product_id INTEGER PRIMARY KEY, sku TEXT, name TEXT,
                       price NUMERIC, category TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER,
                     order_ts TEXT, status TEXT, amount NUMERIC);
CREATE TABLE order_items (order_id INTEGER, line_no INTEGER, product_id INTEGER,
                          qty INTEGER, unit_price NUMERIC,
                          PRIMARY KEY (order_id, line_no));
"""


def _lcg(seed: int):
    x = seed & 0xFFFFFFFF
    while True:
        x = (1103515245 * x + 12345) & 0x7FFFFFFF
        yield x


def generate(out_dir: str, customers: int = 5000, orders: int = 50000,
             products: int = 500, seed: int = 7) -> tuple[str, str]:
    """Write ``source.sqlite`` and ``catalog.yml`` under out_dir; return paths."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    db_path = str(root / "source.sqlite")
    cat_path = str(root / "catalog.yml")
    Path(db_path).unlink(missing_ok=True)

    rng = _lcg(seed)
    con = sqlite3.connect(db_path)
    con.executescript(_DDL)

    base = datetime(2020, 1, 1)
    cust_rows = []
    for i in range(1, customers + 1):
        region = REGIONS[next(rng) % len(REGIONS)].ljust(5)   # CHAR(5) padding
        ts = (base + timedelta(days=next(rng) % 1500,
                               seconds=next(rng) % 86400)).strftime("%Y-%m-%d %H:%M:%S")
        cust_rows.append((i, f"Customer {i}", f"user{i}@example.com",
                          region, ts, next(rng) % 5 > 0))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", cust_rows)

    prod_rows = []
    for i in range(1, products + 1):
        price = round(5 + (next(rng) % 50000) / 100.0, 2)
        prod_rows.append((i, f"SKU-{i:06d}", f"Product {i}", price,
                          CATEGORIES[next(rng) % len(CATEGORIES)]))
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?)", prod_rows)

    order_rows, item_rows = [], []
    for oid in range(1, orders + 1):
        cid = 1 + next(rng) % customers
        ts = (base + timedelta(days=next(rng) % 1600,
                               seconds=next(rng) % 86400)).strftime("%Y-%m-%d %H:%M:%S")
        n_lines = 1 + next(rng) % 4
        total = 0.0
        for line in range(1, n_lines + 1):
            pid = 1 + next(rng) % products
            qty = 1 + next(rng) % 6
            unit = round(5 + (next(rng) % 50000) / 100.0, 2)
            total += qty * unit
            item_rows.append((oid, line, pid, qty, unit))
        order_rows.append((oid, cid, ts, STATUSES[next(rng) % len(STATUSES)],
                           round(total, 2)))
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", order_rows)
    con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", item_rows)
    con.commit()
    con.close()

    Path(cat_path).write_text(CATALOG_YAML, encoding="utf-8")
    log.info("generate.done", extra={
        "source": db_path, "customers": customers, "orders": orders,
        "order_items": len(item_rows), "products": products,
    })
    return db_path, cat_path
