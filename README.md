# warehouse-migration-kit

**Migrate a legacy RDBMS to a cloud warehouse — and prove not a single row or dollar drifted.**

[![ci](https://img.shields.io/badge/ci-pipeline-blue)](.github/workflows/ci.yml)
[![tests](https://img.shields.io/badge/tests-30%20passing-brightgreen)](tests/)
[![coverage](https://img.shields.io/badge/coverage-94%25-brightgreen)](tests/)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![license](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Moving the data is the easy 80%. The senior 20% is standing in front of a
cut-over meeting and saying *"the warehouse is byte-for-byte the source, here's
the proof, or here are the exact 37 rows that aren't."* `wmk` is the proof.

```
$ wmk reconcile --catalog catalog.yml --source source.sqlite --target warehouse.duckdb
========================================================================
wmk reconciliation :: DRIFT DETECTED
========================================================================
table               src rows    tgt rows    status
------------------------------------------------------------------------
customers              3,000       3,000      PASS
products                 400         400      FAIL
    - price: checksum (e.g. keys 125, 19, 108, 140, 10)
orders                30,000      30,000      FAIL
    - amount: checksum (e.g. keys 125, 19, 108, 140, 10)
order_items           30,003      30,003      FAIL
    - unit_price: checksum (e.g. keys 15|1, 18|1, 187|1, 108|1, 1|2)
------------------------------------------------------------------------
business value drift across all tables: $455.43
reconciled in 1.66s   verdict: DO NOT CUT OVER
$ echo $?
1
```

That run caught a migration that dropped the cents off every money column — a
bug that passes a row-count check, passes a spot check, and quietly misstates
every financial report downstream. `wmk` names the columns, the example keys,
and the dollar figure, and exits non-zero so CI blocks the cut-over.

## Executive summary

A migration that "looks done" and a migration that is *proven correct* are
different deliverables. Row counts match long after the data has silently
diverged — a truncated timestamp, a dropped decimal, a blank-padded string, a
handful of rows lost in a bad batch. `wmk` treats the migration as done only
when a layered reconciliation says source and target agree, and quantifies any
disagreement in business terms (**"$455.43 of order value drifted, do not cut
over"**) rather than a wall of row diffs. It is a read-only check that runs in
CI and gates the cut-over.

## How it works

```mermaid
flowchart LR
    subgraph SRC[Legacy source · SQLite]
      S[(tables)]
    end
    CAT[catalog.yml<br/>legacy types + PKs]
    subgraph TGT[Cloud warehouse · DuckDB → Snowflake DDL]
      T[(tables)]
    end

    CAT --> X
    S -->|extract as text| X[Arrow staging]
    X -->|cast in-engine| T
    CAT --> DDL[translate-ddl<br/>Snowflake DDL]

    S --> R{reconcile}
    T --> R
    R -->|aggregates agree| OK[PARITY · exit 0]
    R -->|disagree| P[pinpoint: PK diff + row sample]
    P --> DR[DRIFT · columns, keys, $ · exit 1]
```

The migration extracts each column **as text** (an "unload"), stages it through
Arrow, and casts it **in the target engine** — the same stage-then-cast pattern
real ELT uses, and it sidesteps the source's loose typing. The catalog drives
both the target DDL and the reconciliation, so the schema you create and the
schema you verify can't diverge.

Reconciliation runs cheapest-first:

1. **Aggregates, one scan per side, in-engine.** Row count, per-column NULL
   count, per-column cross-engine checksum, and the business-value sum.
2. **Pinpoint, only where step 1 disagrees.** Pull primary keys to find rows
   missing/extra in the target, and sample aligned rows to name the exact
   columns that drifted with example keys.

### The cross-engine checksum

The checksum is the heart of the tool. A column fingerprint has to be identical
across two engines that render the same value differently. `wmk` registers **one
Python canonicalizer as a UDF in both engines** and pushes the aggregation into
SQL:

```sql
SELECT SUM(wmk_hash(CAST(col AS TEXT), 'num', 2)) FROM orders;   -- both engines
```

Because both engines call the *same* function, their sums are comparable by
construction — there's no second implementation to keep in sync. See
[ADR-001](docs/ADR-001-cross-engine-checksums.md).

## Tech stack

| Choice | Why |
|---|---|
| **DuckDB** (target) | Local stand-in for Snowflake — real analytical SQL, real types (`DECIMAL`, `TIMESTAMP`), zero infra. `wmk` also emits real Snowflake DDL. |
| **SQLite** (source) | Zero-infra legacy stand-in that is genuinely a *different engine*, so reconciliation is a true cross-engine check. |
| **pyarrow** | Columnar staging for the load. Per-row `executemany` ran ~3k rows/s; Arrow bulk insert hit ~190k rows/s with exact decimals. |
| **Shared Python UDF** | One canonicalizer in both engines makes checksums agree across engines without per-dialect SQL. |
| **stdlib only for the core** | `sqlite3`, `hashlib`, `decimal`, `argparse`. YAML is optional (built-in mini-parser fallback). |

## Quickstart (2 minutes)

```bash
pip install -e ".[dev]"

# 1. Generate a synthetic legacy retail source (+ catalog)
wmk generate ./demo --customers 5000 --orders 50000

# 2. See the target schema wmk will create (real Snowflake DDL, annotated)
wmk translate-ddl --catalog ./demo/catalog.yml

# 3. Migrate into the target warehouse
wmk migrate --catalog ./demo/catalog.yml \
  --source ./demo/source.sqlite --target ./demo/warehouse.duckdb

# 4. Prove it (exit 0 = parity, exit 1 = drift)
wmk reconcile --catalog ./demo/catalog.yml \
  --source ./demo/source.sqlite --target ./demo/warehouse.duckdb

# See a failure caught: migrate with a deliberate bug, then reconcile
wmk migrate --catalog ./demo/catalog.yml --source ./demo/source.sqlite \
  --target ./demo/bad.duckdb --break-mode round_money
wmk reconcile --catalog ./demo/catalog.yml --source ./demo/source.sqlite \
  --target ./demo/bad.duckdb --markdown
```

A ready-to-run source and catalog are committed under [`examples/`](examples/).

## The hardest problem: making two engines agree on "equal"

Every hard bug in this project was a case of two engines disagreeing about
whether two values are the same. All three below are real and reproducible in
this repo — run the `--break-mode` demos.

- **Oracle `CHAR(n)` is blank-padded; the warehouse `VARCHAR` is not.** `'WEST'`
  in the source is stored as `'WEST '`. A naive checksum sees two different
  strings and screams drift on a faithful migration. The canonicalizer rtrims
  `char`-kind columns, so `region` reconciles clean — proving the normalizer
  works, not that the check is asleep.
- **`10.5` vs `10.50`.** The same `NUMBER(_,2)` renders with or without the
  trailing zero depending on engine. The canonicalizer re-parses to `Decimal`
  and quantizes to the declared scale before hashing.
- **SQLite `SUM` overflowed.** The first checksum used an 8-byte hash; summing
  it in SQLite raised `integer overflow`. Dropping to a 32-bit unsigned hash
  keeps the in-engine `SUM` inside a signed 64-bit accumulator for datasets into
  the billions — without giving up meaningful collision resistance for a
  column-level fingerprint.

The lesson threaded through all three: **push the aggregation into the engine,
but own the definition of "equal" in one place.**

## Performance

Measured on the committed benchmark (`python benchmark/run.py --orders 200000`),
422,003 rows across 4 tables, single process. Numbers are machine-dependent;
regenerate locally.

| Stage | Rows | Time | Throughput |
|---|---:|---:|---:|
| Migrate (extract + Arrow load + cast) | 422,003 | 2.22s | ~190,000 rows/s |
| Reconcile (parity) | 422,003 | 8.89s | ~47,000 rows/s |
| Reconcile (drift + pinpoint) | 422,003 | 9.81s | ~43,000 rows/s |

Reconcile is slower than the load because the checksum is a per-value Python UDF
in both engines — the price of cross-engine correctness. See
[benchmark/results.md](benchmark/results.md).

## Security & compliance

- **The source is read-only.** The tool never issues a write to the source; CI
  asserts the source file is byte-identical (md5) before and after a full run.
- **Data can stay put.** `translate-ddl` emits the target schema as a reviewable
  artifact; nothing phones home, and the check runs wherever the two databases
  are reachable.
- **No secrets in code.** Connection details are paths/args; real deployments
  pass warehouse credentials via environment, never source.
- **Auditable output.** `--json` and `--markdown` produce artifacts you can
  attach to a migration ticket or archive as a sign-off record.

## Failure modes

| Exit | Meaning | Cause |
|---:|---|---|
| `0` | parity / success | source and target agree |
| `1` | **drift detected** | a reconciliation check failed — CI gate should block cut-over |
| `2` | bad config | catalog missing a PK, unknown legacy type, invalid `value_column` |
| `3` | IO / engine error | source/target not found, connection or query failure |

Unknown legacy types **fail loudly** (exit 2) rather than defaulting to
`VARCHAR` and silently corrupting a column — see
[ADR-002](docs/ADR-002-catalog-as-contract.md).

## What this deliberately leaves out

- **A live Snowflake connector.** The target is DuckDB (Snowflake-shaped SQL and
  types); `wmk` emits real Snowflake DDL but does not open a Snowflake session.
  A connector would slot in behind the same `Side` abstraction the reconciler
  already uses.
- **A native-hash fast path.** The checksum favors cross-engine correctness over
  raw speed. Where an engine's native hash can be made to match the
  canonicalizer, it would push the per-value cost out of Python.
- **Incremental / CDC reconciliation.** This checks a full snapshot; a watermark
  or partition-scoped mode is the natural next step for continuously-syncing
  tables.
- **More dialects.** The type table covers the Oracle/Teradata families; other
  legacy systems are added case by case (each independently testable).

## Design decisions

- [ADR-001 — Cross-engine checksums via a shared canonicalizer UDF](docs/ADR-001-cross-engine-checksums.md)
- [ADR-002 — The catalog is the contract; type translation fails loud](docs/ADR-002-catalog-as-contract.md)

## Development

```bash
pip install -e ".[dev]"
ruff check src tests
pytest --cov=wmk --cov-report=term-missing
```

## License

Apache-2.0 — see [LICENSE](LICENSE).
