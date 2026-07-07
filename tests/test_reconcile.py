import sqlite3

import duckdb
import pytest

from wmk.catalog import load
from wmk.generate import generate
from wmk.migrate import migrate
from wmk.reconcile import reconcile


@pytest.fixture
def demo(tmp_path):
    src, cat = generate(str(tmp_path / "d"), customers=300, orders=1500, products=80)
    return src, cat, str(tmp_path / "t.duckdb")


def _migrate_and_reconcile(src, cat_path, target, break_mode="none"):
    catalog = load(cat_path)
    con = duckdb.connect(target)
    migrate(src, con, catalog, break_mode=break_mode)
    con.close()
    scon = sqlite3.connect(src)
    tcon = duckdb.connect(target, read_only=True)
    report = reconcile(scon, tcon, catalog)
    scon.close()
    tcon.close()
    return report


def test_faithful_migration_is_parity(demo):
    src, cat, target = demo
    report = _migrate_and_reconcile(src, cat, target)
    assert report.ok
    # Value sum is an approximate DOUBLE aggregate; faithful load agrees to the cent.
    assert report.total_value_drift < 0.01


def test_char_padding_does_not_false_positive(demo):
    # region is CHAR(5), blank-padded in the source but not the target.
    src, cat, target = demo
    report = _migrate_and_reconcile(src, cat, target)
    customers = next(t for t in report.tables if t.table == "customers")
    region = next(c for c in customers.columns if c.name == "region")
    assert region.checksum_match      # normalizer trimmed the padding


def test_round_money_detected_with_dollar_drift(demo):
    src, cat, target = demo
    report = _migrate_and_reconcile(src, cat, target, break_mode="round_money")
    assert not report.ok
    orders = next(t for t in report.tables if t.table == "orders")
    assert any(c.name == "amount" for c in orders.failed_columns)
    assert report.total_value_drift > 0


def test_truncate_dates_detected(demo):
    src, cat, target = demo
    report = _migrate_and_reconcile(src, cat, target, break_mode="truncate_dates")
    orders = next(t for t in report.tables if t.table == "orders")
    assert any(c.name == "order_ts" for c in orders.failed_columns)


def test_dropped_rows_detected(demo):
    src, cat, target = demo
    report = _migrate_and_reconcile(src, cat, target, break_mode="drop_rows")
    orders = next(t for t in report.tables if t.table == "orders")
    assert not orders.count_match
    assert orders.pk_missing_in_target > 0
