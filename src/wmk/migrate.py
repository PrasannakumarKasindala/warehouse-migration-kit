"""Move the data: source (SQLite) -> target (DuckDB, standing in for Snowflake).

Steps per table: translate the legacy types, create the target table, then stream
rows across in batches. ``break_mode`` deliberately introduces a realistic
migration bug so the reconciler has something to catch in a demo -- the sort of
bug that ships silently in a real migration and misstates a downstream report.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from .catalog import Catalog, Table
from .logging_setup import get_logger
from .types import translate

log = get_logger()

_BATCH = 20_000


@dataclass
class TableLoad:
    table: str
    rows: int
    elapsed_s: float


def target_ddl(table: Table, dialect: str, engine: str = "duckdb") -> str:
    cols = []
    for c in table.columns:
        t = translate(c.legacy_type, dialect)
        typ = t.snowflake if engine == "snowflake" else t.duckdb
        null = "" if c.nullable else " NOT NULL"
        cols.append(f"    {c.name} {typ}{null}")
    pk = f",\n    PRIMARY KEY ({', '.join(table.pk_columns)})" if table.pk_columns else ""
    return f"CREATE TABLE {table.name} (\n" + ",\n".join(cols) + pk + "\n);"


def _transform(table: Table, col_kinds: dict, break_mode: str):
    """Return a per-row transformer (rows are text) implementing the fault, or None."""
    if break_mode in ("none", "drop_rows"):
        return None
    idx = {c.name: i for i, c in enumerate(table.columns)}

    if break_mode == "truncate_dates":
        ts_cols = [i for c, i in idx.items() if col_kinds.get(c) == "ts"]
        if not ts_cols:
            return None

        def f(row):
            row = list(row)
            for i in ts_cols:
                if isinstance(row[i], str) and len(row[i]) >= 10:
                    row[i] = row[i][:10]      # drop the time -> silent truncation
            return row
        return f

    if break_mode == "round_money":
        money = [i for c, i in idx.items()
                 if col_kinds.get(c) == "num" and c in ("amount", "unit_price", "price")]
        if not money:
            return None

        def f(row):
            row = list(row)
            for i in money:
                if row[i] is not None:
                    row[i] = str(round(float(row[i])))   # drops the cents
            return row
        return f

    return None


def migrate(source: str, target_con, catalog: Catalog, dialect: str = "oracle",
            break_mode: str = "none") -> list[TableLoad]:
    import pyarrow as pa

    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)  # source is read-only
    loads: list[TableLoad] = []

    for table in catalog.tables:
        t0 = time.perf_counter()
        trans = {c.name: translate(c.legacy_type, dialect) for c in table.columns}
        col_kinds = {n: t.kind for n, t in trans.items()}
        target_con.execute(f"DROP TABLE IF EXISTS {table.name}")
        target_con.execute(target_ddl(table, dialect, engine="duckdb"))

        names = [c.name for c in table.columns]
        # Extract as text (an "unload"), then cast in-engine on load. This mirrors
        # real ELT staging and sidesteps SQLite's dynamic typing.
        text_select = ", ".join(f"CAST({n} AS TEXT)" for n in names)
        casts = ", ".join(f"CAST({n} AS {trans[n].duckdb})" for n in names)
        transform = _transform(table, col_kinds, break_mode)
        drop_rows = break_mode == "drop_rows"

        cur = src.execute(f"SELECT {text_select} FROM {table.name}")
        total = 0
        while True:
            rows = cur.fetchmany(_BATCH)
            if not rows:
                break
            if drop_rows and table.value_column and len(rows) > 1:
                rows = rows[:-1]                       # lose one row per batch
            if transform:
                rows = [transform(r) for r in rows]
            # Columnar Arrow staging -> fast bulk insert with in-engine casts.
            columns = {names[i]: pa.array([r[i] for r in rows], pa.string())
                       for i in range(len(names))}
            target_con.register("wmk_stg", pa.table(columns))
            target_con.execute(
                f"INSERT INTO {table.name} SELECT {casts} FROM wmk_stg"
            )
            target_con.unregister("wmk_stg")
            total += len(rows)

        elapsed = time.perf_counter() - t0
        loads.append(TableLoad(table.name, total, elapsed))
        log.info("migrate.table", extra={
            "table": table.name, "rows": total, "elapsed_s": round(elapsed, 3),
            "break_mode": break_mode,
        })

    src.close()
    return loads
