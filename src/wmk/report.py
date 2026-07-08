"""Render the reconciliation verdict, and emit target DDL.

Three renderings: a terminal sign-off, JSON for CI, and a Markdown report you can
attach to a migration ticket. Plus ``emit_ddl`` -- the translated Snowflake DDL,
with each non-obvious mapping annotated -- so the same catalog that reconciles
also produces the schema you create in the warehouse.
"""

from __future__ import annotations

import json

from .catalog import Catalog
from .migrate import target_ddl
from .reconcile import ReconReport, TableRecon
from .types import translate


def _table_reasons(t: TableRecon) -> list[str]:
    r = []
    if not t.count_match:
        r.append(f"row count {t.rows_src:,} -> {t.rows_tgt:,}")
    for c in t.failed_columns:
        why = []
        if not c.checksum_match:
            why.append("checksum")
        if not c.nulls_match:
            why.append(f"nulls {c.null_src}->{c.null_tgt}")
        ex = t.drift_examples.get(c.name)
        detail = f" (e.g. keys {', '.join(ex['keys'])})" if ex and ex["keys"] else ""
        r.append(f"{c.name}: {', '.join(why)}{detail}")
    if t.pk_missing_in_target:
        r.append(f"{t.pk_missing_in_target:,} keys missing in target")
    if t.pk_extra_in_target:
        r.append(f"{t.pk_extra_in_target:,} extra keys in target")
    if t.pinpoint_skipped:
        r.append("table too large for exhaustive key diff; "
                 "relied on count + checksum signals")
    return r


def render_text(report: ReconReport) -> str:
    out, a = [], lambda s: out.append(s)
    verdict = "PARITY" if report.ok else "DRIFT DETECTED"
    a("=" * 72)
    a(f"wmk reconciliation :: {verdict}")
    a("=" * 72)
    a(f"{'table':<16}{'src rows':>12}{'tgt rows':>12}{'status':>10}")
    a("-" * 72)
    for t in report.tables:
        status = "PASS" if t.ok else "FAIL"
        a(f"{t.table:<16}{t.rows_src:>12,}{t.rows_tgt:>12,}{status:>10}")
        if not t.ok:
            for reason in _table_reasons(t):
                a(f"    - {reason}")
    a("-" * 72)
    if report.total_value_drift >= 0.005:
        a(f"business value drift across all tables: ${report.total_value_drift:,.2f}")
    a(f"reconciled in {report.elapsed_s:.2f}s   "
      f"verdict: {'sign-off OK' if report.ok else 'DO NOT CUT OVER'}")
    return "\n".join(out)


def render_json(report: ReconReport) -> str:
    payload = {
        "verdict": "parity" if report.ok else "drift",
        "elapsed_s": round(report.elapsed_s, 4),
        "total_value_drift": round(report.total_value_drift, 2),
        "tables": [
            {
                "table": t.table,
                "rows_src": t.rows_src,
                "rows_tgt": t.rows_tgt,
                "ok": t.ok,
                "value_sum_src": t.value_sum_src,
                "value_sum_tgt": t.value_sum_tgt,
                "value_drift": t.value_drift,
                "pk_missing_in_target": t.pk_missing_in_target,
                "pk_extra_in_target": t.pk_extra_in_target,
                "pinpoint_skipped": t.pinpoint_skipped,
                "failed_columns": [
                    {
                        "column": c.name,
                        "checksum_match": c.checksum_match,
                        "nulls_match": c.nulls_match,
                        "examples": t.drift_examples.get(c.name, {}).get("keys", []),
                    }
                    for c in t.failed_columns
                ],
            }
            for t in report.tables
        ],
    }
    return json.dumps(payload, indent=2)


def render_markdown(report: ReconReport) -> str:
    verdict = "✅ PARITY — sign-off OK" if report.ok else "❌ DRIFT — do not cut over"
    lines = ["# Migration reconciliation report", "", f"**Verdict:** {verdict}", ""]
    lines.append("| Table | Source rows | Target rows | Status |")
    lines.append("|---|---:|---:|---|")
    for t in report.tables:
        lines.append(f"| {t.table} | {t.rows_src:,} | {t.rows_tgt:,} | "
                     f"{'PASS' if t.ok else 'FAIL'} |")
    for t in report.tables:
        if not t.ok:
            lines += ["", f"### {t.table}"]
            for reason in _table_reasons(t):
                lines.append(f"- {reason}")
    if report.total_value_drift >= 0.005:
        lines += ["", f"**Business value drift:** ${report.total_value_drift:,.2f}"]
    return "\n".join(lines)


def emit_ddl(catalog: Catalog, dialect: str = "oracle") -> str:
    out = [f"-- Snowflake DDL translated from the {dialect} source catalog.",
           "-- Review the annotated mappings before running.", ""]
    for table in catalog.tables:
        notes = []
        for c in table.columns:
            t = translate(c.legacy_type, dialect)
            if t.note:
                notes.append(f"--   {c.name} ({c.legacy_type}): {t.note}")
        if notes:
            out.append(f"-- {table.name} mapping notes:")
            out.extend(notes)
        out.append(target_ddl(table, dialect, engine="snowflake"))
        out.append("")
    return "\n".join(out)
