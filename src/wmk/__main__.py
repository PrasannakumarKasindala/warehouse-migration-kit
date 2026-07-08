"""``wmk`` CLI.

Exit codes: 0 = parity / success, 1 = drift detected (CI gate), 2 = bad
config/catalog, 3 = IO/engine error.
"""

from __future__ import annotations

import argparse
import sys

import duckdb

from . import __version__
from . import catalog as catalog_mod
from .generate import generate
from .logging_setup import get_logger
from .migrate import migrate
from .reconcile import reconcile
from .report import emit_ddl, render_json, render_markdown, render_text

log = get_logger()


def _cmd_generate(args) -> int:
    src, cat = generate(args.out_dir, customers=args.customers,
                        orders=args.orders, products=args.products, seed=args.seed)
    print(f"wrote {src}\nwrote {cat}")
    return 0


def _cmd_translate_ddl(args) -> int:
    cat = catalog_mod.load(args.catalog)
    print(emit_ddl(cat, dialect=args.dialect))
    return 0


def _cmd_migrate(args) -> int:
    cat = catalog_mod.load(args.catalog)
    con = duckdb.connect(args.target)
    loads = migrate(args.source, con, cat, dialect=args.dialect,
                    break_mode=args.break_mode)
    con.close()
    total = sum(load_.rows for load_ in loads)
    for load_ in loads:
        print(f"{load_.table:<16} {load_.rows:>12,} rows  {load_.elapsed_s:6.2f}s")
    print(f"migrated {total:,} rows into {args.target}")
    return 0


def _cmd_reconcile(args) -> int:
    import sqlite3
    cat = catalog_mod.load(args.catalog)
    # mode=ro: the reconciler physically cannot write to the source.
    scon = sqlite3.connect(f"file:{args.source}?mode=ro", uri=True)
    tcon = duckdb.connect(args.target, read_only=True)
    report = reconcile(scon, tcon, cat, dialect=args.dialect)
    scon.close()
    tcon.close()

    if args.json:
        print(render_json(report))
    elif args.markdown:
        print(render_markdown(report))
    else:
        print(render_text(report))
    return 0 if report.ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wmk",
        description="Migrate a legacy RDBMS to a cloud warehouse and prove parity.",
    )
    p.add_argument("--version", action="version", version=f"wmk {__version__}")
    p.add_argument("--dialect", default="oracle", choices=["oracle", "teradata"],
                   help="source SQL dialect (affects e.g. DATE handling)")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="generate a synthetic legacy source + catalog")
    g.add_argument("out_dir")
    g.add_argument("--customers", type=int, default=5000)
    g.add_argument("--orders", type=int, default=50000)
    g.add_argument("--products", type=int, default=500)
    g.add_argument("--seed", type=int, default=7)
    g.set_defaults(func=_cmd_generate)

    d = sub.add_parser("translate-ddl", help="emit target (Snowflake) DDL")
    d.add_argument("--catalog", required=True)
    d.set_defaults(func=_cmd_translate_ddl)

    m = sub.add_parser("migrate", help="extract, translate, and load into the target")
    m.add_argument("--catalog", required=True)
    m.add_argument("--source", required=True, help="source SQLite file")
    m.add_argument("--target", required=True, help="target DuckDB file")
    m.add_argument("--break-mode", default="none",
                   choices=["none", "truncate_dates", "round_money", "drop_rows"],
                   help="inject a realistic migration bug (for demos)")
    m.set_defaults(func=_cmd_migrate)

    r = sub.add_parser("reconcile", help="prove source and target agree")
    r.add_argument("--catalog", required=True)
    r.add_argument("--source", required=True, help="source SQLite file")
    r.add_argument("--target", required=True, help="target DuckDB file")
    r.add_argument("--json", action="store_true")
    r.add_argument("--markdown", action="store_true")
    r.set_defaults(func=_cmd_reconcile)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError) as e:
        log.error("config.invalid", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        log.error("input.not_found", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 3
    except Exception as e:  # engine/IO errors surface cleanly, not as a traceback
        log.error("engine.error", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
