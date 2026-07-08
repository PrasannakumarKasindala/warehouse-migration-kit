# ADR-002: The catalog is the contract; type translation fails loud

- **Status:** accepted
- **Date:** 2026-07-06

## Context

Before any data moves, the target schema has to be created, and every legacy
type has to become a warehouse type. There are two ways to decide those types:
infer them by sampling the source data at runtime, or declare them up front.

The types that matter most for correctness are also the ones sampling gets
wrong. An Oracle `DATE` column whose rows happen to all fall at midnight looks
like a `DATE`; it is actually a timestamp that will truncate the day someone
loads an afternoon order. A `CHAR(5)` that happens to be full-width in the sample
looks like a plain string; its blank-padding shows up later as phantom drift.

## Decision

The source schema is an explicit, reviewable **catalog** (`catalog.yml`) that
carries each column's legacy type verbatim, its nullability, and its primary
key. Nothing is sniffed. The catalog is the single source of truth that both the
DDL emitter and the reconciler read from, so the schema you review is exactly the
schema you migrate and the schema you check.

Type translation (`types.py`) is a small, explicit rule table, and unknown types
**raise** rather than fall back to a default:

```python
raise ValueError(f"no translation rule for legacy type '{legacy_type}'")
```

A migration tool that silently maps an unrecognized type to `VARCHAR` will
happily "succeed" while corrupting a column. Failing loudly turns a silent data
bug into a loud config error that a human resolves once, in review.

The catalog also validates its own integrity on load: every table must declare a
primary key (reconciliation pinpoints drift *by key*, so a table without one
can't be pinpointed), and a declared `value_column` must actually exist.

## Consequences

- Onboarding a real schema is a deliberate step: dump the legacy dictionary into
  a catalog and review it. That review is the point — it's where a human catches
  the `DATE`-with-time and `CHAR`-padding traps before they cost anything.
- The rule table starts small (Oracle/Teradata families) and grows by adding
  cases, each of which is trivially testable in isolation.
- The same catalog drives `translate-ddl` (the schema you create in Snowflake)
  and `reconcile` (the check that it landed correctly), so the two can't diverge.
