"""Benchmark migrate + reconcile throughput at scale.

Generates a synthetic source, migrates it faithfully, reconciles (parity), then
reconciles a deliberately-broken target (drift). Prints a table and, with
``--write``, refreshes results.md. Numbers are machine-dependent; regenerate
locally with:  python benchmark/run.py --orders 200000 --write
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wmk.catalog import load  # noqa: E402
from wmk.generate import generate  # noqa: E402
from wmk.migrate import migrate  # noqa: E402
from wmk.reconcile import reconcile  # noqa: E402


def _reconcile(src, target, catalog):
    scon = sqlite3.connect(src)
    tcon = duckdb.connect(target, read_only=True)
    t0 = time.perf_counter()
    rep = reconcile(scon, tcon, catalog)
    dt = time.perf_counter() - t0
    scon.close()
    tcon.close()
    return rep, dt


def run(orders: int, write: bool) -> None:
    work = Path("/tmp/wmk_bench")
    work.mkdir(exist_ok=True)
    customers = max(1000, orders // 10)
    products = max(200, orders // 100)

    t0 = time.perf_counter()
    src, cat = generate(str(work), customers=customers, orders=orders,
                        products=products)
    gen_dt = time.perf_counter() - t0
    catalog = load(cat)

    total_rows = 0
    con = sqlite3.connect(src)
    for t in catalog.tables:
        total_rows += con.execute(f"SELECT COUNT(*) FROM {t.name}").fetchone()[0]
    con.close()

    target = str(work / "target.duckdb")
    Path(target).unlink(missing_ok=True)
    con = duckdb.connect(target)
    t0 = time.perf_counter()
    migrate(src, con, catalog)
    mig_dt = time.perf_counter() - t0
    con.close()

    parity, rec_dt = _reconcile(src, target, catalog)

    bad = str(work / "bad.duckdb")
    Path(bad).unlink(missing_ok=True)
    con = duckdb.connect(bad)
    migrate(src, con, catalog, break_mode="round_money")
    con.close()
    drift, drift_dt = _reconcile(src, bad, catalog)

    lines = [
        "# Benchmark results",
        "",
        f"Synthetic retail source: **{total_rows:,} rows** across "
        f"{len(catalog.tables)} tables (orders={orders:,}).",
        "Source SQLite -> target DuckDB, single process. Numbers are "
        "machine-dependent; regenerate with "
        f"`python benchmark/run.py --orders {orders} --write`.",
        "",
        "| Stage | Rows | Time | Throughput |",
        "|---|---:|---:|---:|",
        f"| Generate source | {total_rows:,} | {gen_dt:.2f}s | "
        f"{total_rows / gen_dt:,.0f} rows/s |",
        f"| Migrate (extract+load) | {total_rows:,} | {mig_dt:.2f}s | "
        f"{total_rows / mig_dt:,.0f} rows/s |",
        f"| Reconcile (parity) | {total_rows:,} | {rec_dt:.2f}s | "
        f"{total_rows / rec_dt:,.0f} rows/s |",
        f"| Reconcile (drift + pinpoint) | {total_rows:,} | {drift_dt:.2f}s | "
        f"{total_rows / drift_dt:,.0f} rows/s |",
        "",
        f"Parity verdict: **{'PARITY' if parity.ok else 'DRIFT'}**. "
        f"Broken-target verdict: **{'DRIFT' if not drift.ok else 'PARITY'}**, "
        f"business value drift **${drift.total_value_drift:,.2f}**.",
        "",
        "Reconciliation does one aggregate scan per side (count + per-column null "
        "count + per-column cross-engine checksum + business-value sum), then "
        "escalates to primary-key and row-level pinpointing only for tables that "
        "disagree.",
    ]
    report = "\n".join(lines)
    print(report)
    if write:
        Path(__file__).with_name("results.md").write_text(report + "\n",
                                                          encoding="utf-8")
        print("\n[wrote benchmark/results.md]")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", type=int, default=200_000)
    ap.add_argument("--write", action="store_true")
    run(**vars(ap.parse_args()))
