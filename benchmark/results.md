# Benchmark results

Synthetic retail source: **422,003 rows** across 4 tables (orders=200,000).
Source SQLite -> target DuckDB, single process. Numbers are machine-dependent; regenerate with `python benchmark/run.py --orders 200000 --write`.

| Stage | Rows | Time | Throughput |
|---|---:|---:|---:|
| Generate source | 422,003 | 2.45s | 171,984 rows/s |
| Migrate (extract+load) | 422,003 | 2.22s | 190,058 rows/s |
| Reconcile (parity) | 422,003 | 8.89s | 47,458 rows/s |
| Reconcile (drift + pinpoint) | 422,003 | 9.81s | 43,031 rows/s |

Parity verdict: **PARITY**. Broken-target verdict: **DRIFT**, business value drift **$3,173.31**.

Reconciliation does one aggregate scan per side (count + per-column null count + per-column cross-engine checksum + business-value sum), then escalates to primary-key and row-level pinpointing only for tables that disagree.
