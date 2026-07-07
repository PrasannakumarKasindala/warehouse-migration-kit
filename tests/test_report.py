import sqlite3

import duckdb

from wmk.catalog import load
from wmk.generate import generate
from wmk.migrate import migrate
from wmk.reconcile import reconcile
from wmk.report import emit_ddl, render_markdown, render_text


def _report(tmp_path, break_mode="none"):
    src, cat = generate(str(tmp_path / "d"), customers=150, orders=600, products=40)
    catalog = load(cat)
    con = duckdb.connect(str(tmp_path / "t.duckdb"))
    migrate(src, con, catalog, break_mode=break_mode)
    con.close()
    scon = sqlite3.connect(src)
    tcon = duckdb.connect(str(tmp_path / "t.duckdb"), read_only=True)
    rep = reconcile(scon, tcon, catalog)
    scon.close()
    tcon.close()
    return rep, catalog


def test_render_text_parity(tmp_path):
    rep, _ = _report(tmp_path)
    out = render_text(rep)
    assert "PARITY" in out and "sign-off OK" in out


def test_render_markdown_drift_lists_dollars(tmp_path):
    rep, _ = _report(tmp_path, break_mode="round_money")
    md = render_markdown(rep)
    assert "DRIFT" in md
    assert "Business value drift" in md
    assert "amount" in md


def test_emit_ddl_teradata_date_is_date(tmp_path):
    _rep, catalog = _report(tmp_path)
    ddl = emit_ddl(catalog, dialect="teradata")
    # Under teradata, DATE has no time component, so it stays DATE (not TIMESTAMP).
    assert "signup_ts DATE" in ddl
