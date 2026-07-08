"""Prove the migration is correct -- or say exactly where it isn't.

Reconciliation runs in layers, cheapest first, because pulling millions of rows
across the wire to compare them is the thing you do *last*, only where a cheap
signal already says something is wrong:

1. **Aggregates (one scan per side, in-engine):** row count, per-column NULL
   count, per-column checksum, and the business value SUM. The checksum is
   ``SUM(wmk_hash(...))`` using the shared canonicalizer, so source and target
   are comparable across two different engines.
2. **Pinpoint (only for tables that disagree):** pull primary keys to find rows
   missing/extra on the target, and sample aligned rows to name the exact
   columns that drifted and example keys -- turning "orders is wrong" into
   "orders.amount differs on 37 keys, e.g. 100482, 100517".

The source is read-only throughout.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import normalize
from .catalog import Catalog, Table
from .logging_setup import get_logger
from .types import translate

log = get_logger()

FLOAT_TOL = 0.01          # tolerance for approximate (FLOAT) value sums
SAMPLE_ROWS = 200         # aligned rows pulled per side to pinpoint drift
MAX_PINPOINT_KEYS = 10_000_000   # cap on the exhaustive PK-set diff (memory guard)


class Side:
    def __init__(self, con, engine: str):
        self.con = con
        self.engine = engine
        self.textcast = "TEXT" if engine == "sqlite" else "VARCHAR"
        self.numcast = "REAL" if engine == "sqlite" else "DOUBLE"
        normalize.register(con, engine)

    def one(self, sql: str):
        return self.con.execute(sql).fetchone()

    def all(self, sql: str):
        return self.con.execute(sql).fetchall()


@dataclass
class ColumnCheck:
    name: str
    kind: str
    null_src: int
    null_tgt: int
    checksum_src: int
    checksum_tgt: int

    @property
    def nulls_match(self) -> bool:
        return self.null_src == self.null_tgt

    @property
    def checksum_match(self) -> bool:
        return self.checksum_src == self.checksum_tgt

    @property
    def ok(self) -> bool:
        return self.nulls_match and self.checksum_match


@dataclass
class TableRecon:
    table: str
    rows_src: int
    rows_tgt: int
    columns: list[ColumnCheck] = field(default_factory=list)
    pk_missing_in_target: int = 0
    pk_extra_in_target: int = 0
    pinpoint_skipped: bool = False
    value_column: str | None = None
    value_sum_src: float | None = None
    value_sum_tgt: float | None = None
    drift_examples: dict = field(default_factory=dict)   # col -> {"rows":n,"keys":[...]}

    @property
    def count_match(self) -> bool:
        return self.rows_src == self.rows_tgt

    @property
    def value_drift(self) -> float | None:
        if self.value_sum_src is None or self.value_sum_tgt is None:
            return None
        return abs(self.value_sum_src - self.value_sum_tgt)

    @property
    def failed_columns(self) -> list[ColumnCheck]:
        return [c for c in self.columns if not c.ok]

    @property
    def ok(self) -> bool:
        return (self.count_match and not self.failed_columns
                and self.pk_missing_in_target == 0 and self.pk_extra_in_target == 0)


@dataclass
class ReconReport:
    tables: list[TableRecon] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return all(t.ok for t in self.tables)

    @property
    def total_value_drift(self) -> float:
        return sum(t.value_drift or 0.0 for t in self.tables)


def _metrics_sql(table: Table, side: Side, dialect: str) -> str:
    parts = ["COUNT(*)"]
    for c in table.columns:
        t = translate(c.legacy_type, dialect)
        parts.append(f"SUM(CASE WHEN {c.name} IS NULL THEN 1 ELSE 0 END)")
        parts.append(
            f"SUM(wmk_hash(CAST({c.name} AS {side.textcast}), '{t.kind}', {t.scale}))"
        )
    if table.value_column:
        parts.append(f"SUM(CAST({table.value_column} AS {side.numcast}))")
    return f"SELECT {', '.join(parts)} FROM {table.name}"


def _read_metrics(table: Table, side: Side, dialect: str):
    row = side.one(_metrics_sql(table, side, dialect))
    count = row[0] or 0
    per_col = {}
    i = 1
    for c in table.columns:
        per_col[c.name] = (row[i] or 0, row[i + 1] or 0)   # (nulls, checksum)
        i += 2
    value_sum = row[i] if table.value_column else None
    return count, per_col, value_sum


def _pinpoint(table: Table, src: Side, tgt: Side, recon: TableRecon,
              dialect: str) -> None:
    pk = table.pk_columns
    pk_sel = ", ".join(pk)

    # PK set difference (cast to text for a portable, engine-agnostic key).
    def pk_set(side: Side):
        key = " || '|' || ".join(f"CAST({p} AS {side.textcast})" for p in pk)
        return {r[0] for r in side.all(f"SELECT {key} FROM {table.name}")}

    # Pulling every key into memory is bounded: skip the exhaustive set diff on
    # very large tables and lean on the count + checksum signals instead.
    if max(recon.rows_src, recon.rows_tgt) <= MAX_PINPOINT_KEYS:
        s_keys, t_keys = pk_set(src), pk_set(tgt)
        recon.pk_missing_in_target = len(s_keys - t_keys)
        recon.pk_extra_in_target = len(t_keys - s_keys)
    else:
        recon.pinpoint_skipped = True

    # Align a sample of common rows and diff column by column.
    kinds = {c.name: translate(c.legacy_type, dialect) for c in table.columns}
    cols = [c.name for c in table.columns]
    colsel = ", ".join(cols)

    def sample(side: Side):
        rows = side.all(
            f"SELECT {colsel} FROM {table.name} ORDER BY {pk_sel} LIMIT {SAMPLE_ROWS}"
        )
        out = {}
        pk_idx = [cols.index(p) for p in pk]
        for r in rows:
            out["|".join(str(r[i]) for i in pk_idx)] = r
        return out

    s_rows, t_rows = sample(src), sample(tgt)
    common = s_rows.keys() & t_rows.keys()
    for key in common:
        sr, tr = s_rows[key], t_rows[key]
        for j, col in enumerate(cols):
            t = kinds[col]
            if normalize.canonical(sr[j], t.kind, t.scale) != \
               normalize.canonical(tr[j], t.kind, t.scale):
                d = recon.drift_examples.setdefault(col, {"rows": 0, "keys": []})
                d["rows"] += 1
                if len(d["keys"]) < 5:
                    d["keys"].append(key)


def reconcile(source_con, target_con, catalog: Catalog,
              dialect: str = "oracle") -> ReconReport:
    src = Side(source_con, "sqlite")
    tgt = Side(target_con, "duckdb")
    t0 = time.perf_counter()
    report = ReconReport()

    for table in catalog.tables:
        c_src, cols_src, vsum_src = _read_metrics(table, src, dialect)
        c_tgt, cols_tgt, vsum_tgt = _read_metrics(table, tgt, dialect)

        recon = TableRecon(
            table=table.name, rows_src=c_src, rows_tgt=c_tgt,
            value_column=table.value_column,
            value_sum_src=vsum_src, value_sum_tgt=vsum_tgt,
        )
        for c in table.columns:
            ns, cs = cols_src[c.name]
            nt, ct = cols_tgt[c.name]
            recon.columns.append(ColumnCheck(
                name=c.name, kind=translate(c.legacy_type, dialect).kind,
                null_src=ns, null_tgt=nt, checksum_src=cs, checksum_tgt=ct,
            ))

        # Escalate to pinpointing only when a cheap signal already disagrees.
        if not recon.count_match or recon.failed_columns:
            _pinpoint(table, src, tgt, recon, dialect)

        report.tables.append(recon)
        log.info("reconcile.table", extra={
            "table": table.name, "rows_src": c_src, "rows_tgt": c_tgt,
            "ok": recon.ok, "failed_columns": [c.name for c in recon.failed_columns],
            "value_drift": recon.value_drift,
        })

    report.elapsed_s = time.perf_counter() - t0
    return report
