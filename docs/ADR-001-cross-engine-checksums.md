# ADR-001: Cross-engine checksums via a shared canonicalizer UDF

- **Status:** accepted
- **Date:** 2026-07-05

## Context

The point of this tool is to prove that data migrated from a legacy source to a
cloud warehouse is *the same data*. "The same" has to survive two different
engines that store and render values differently:

- Oracle `CHAR(n)` is blank-padded; the warehouse `VARCHAR` is not.
- A `NUMBER(12,2)` may render as `10.5` in one engine and `10.50` in the other.
- Oracle `DATE` carries a time; a naive target column drops it.
- `NULL` and empty string are distinct and must stay distinct.

A checksum that ignores any of these reports drift that isn't real, or — worse —
agreement that isn't real. We need a per-column fingerprint that is (a) identical
across both engines for identical logical values, and (b) cheap enough to run on
tens of millions of rows.

## Options considered

1. **Pull every row into the app and hash there.** Correct and simple, but drags
   the entire table across the wire from both systems. This is exactly what you
   *don't* do at warehouse scale, and it makes the source's cost the bottleneck.
2. **Use each engine's native hash (`MD5`, `HASH`) in SQL.** Fast, but the
   engines disagree — different algorithms, and even the same algorithm sees
   different input bytes because of the rendering differences above. Making two
   native hashes agree means canonicalizing *inside each dialect's SQL*, which is
   a pile of per-engine string/date/decimal functions that drift out of sync.
3. **One canonicalizer, registered as a UDF in both engines, aggregated in SQL.**
   Write the normalization once in Python (rtrim CHAR, quantize decimals to
   scale, normalize timestamps, NULL sentinel), register it as `wmk_hash(...)` in
   both SQLite and DuckDB, and compute `SUM(wmk_hash(col))` inside each engine.

## Decision

Option 3. The canonicalization logic lives in exactly one place
(`normalize.canonical`), so both sides are comparable *by construction* — there
is no second implementation to keep in sync. The `SUM` aggregation still runs
inside each engine, so we scan each table once per side and move only the
aggregate across the wire, not the rows.

Two concrete constraints shaped the implementation:

- **The hash is 32-bit unsigned.** The first cut used 8 bytes; SQLite's `SUM`
  over integer hashes overflowed its 64-bit accumulator and raised
  `integer overflow`. A 32-bit value keeps `SUM` well inside range for datasets
  into the billions of rows.
- **Values are passed to the UDF as text and re-parsed.** That erases each
  engine's rendering quirks (`10.5` vs `10.50`) before hashing, so the UDF
  output depends only on the logical value and its declared kind.

## Consequences

- Adding a new engine means registering the *same* function against a new
  connection — not writing a new canonicalizer.
- The checksum is a per-value Python call, so reconcile throughput (tens of
  thousands of rows/second) is lower than the Arrow-based load (hundreds of
  thousands). That is an accepted trade of speed for cross-engine correctness;
  a native-hash fast path is noted as future work.
- Order-independence comes free: `SUM` doesn't care about row order, so we don't
  have to sort either side to compare.
