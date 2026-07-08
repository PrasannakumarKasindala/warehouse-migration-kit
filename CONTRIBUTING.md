# Contributing

Thanks for your interest in `warehouse-migration-kit`.

## Getting set up

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Before you open a PR

```bash
ruff check src tests benchmark
pytest --cov=wmk --cov-report=term-missing
```

- Keep coverage at or above its current level.
- Every new legacy type mapping in `types.py` needs a test, and — if it has a
  cross-engine gotcha (padding, precision, time component) — a normalization
  case in `test_types_normalize.py` proving source and target hash equal.
- Reconciliation checks should stay **read-only against the source**. The CI
  smoke job asserts the source file is byte-identical before and after a run;
  don't add anything that writes to it.

## Design notes

Two decisions are load-bearing and documented as ADRs; please read them before
changing the checksum or type-translation logic:

- [ADR-001 — Cross-engine checksums via a shared canonicalizer UDF](docs/ADR-001-cross-engine-checksums.md)
- [ADR-002 — The catalog is the contract; type translation fails loud](docs/ADR-002-catalog-as-contract.md)

## Commit style

Conventional Commits (`feat:`, `fix:`, `perf:`, `docs:`, `test:`, `build:`,
`chore:`). Keep the subject imperative and under ~72 characters; put the *why*
in the body for anything non-obvious.
