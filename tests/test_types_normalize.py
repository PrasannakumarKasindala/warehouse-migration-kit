import pytest

from wmk.normalize import canonical, value_hash
from wmk.types import translate


def test_number_scale_preserved():
    t = translate("NUMBER(10,2)")
    assert t.kind == "num" and t.scale == 2
    assert t.snowflake == "NUMBER(10,2)"


def test_integer_number():
    t = translate("NUMBER(10,0)")
    assert t.kind == "int"
    assert t.snowflake == "NUMBER(10,0)"


def test_char_flags_padding():
    t = translate("CHAR(5)")
    assert t.kind == "char"
    assert "pad" in t.note.lower()


def test_oracle_date_becomes_timestamp():
    t = translate("DATE", dialect="oracle")
    assert t.kind == "ts" and t.snowflake == "TIMESTAMP_NTZ"


def test_teradata_date_stays_date():
    t = translate("DATE", dialect="teradata")
    assert t.kind == "date" and t.snowflake == "DATE"


def test_varchar2():
    assert translate("VARCHAR2(50)").snowflake == "VARCHAR(50)"


def test_unknown_type_raises():
    with pytest.raises(ValueError):
        translate("SDO_GEOMETRY")


def test_char_padding_normalizes_equal():
    # A blank-padded source value and an unpadded target value must hash equal.
    assert value_hash("WEST ", "char") == value_hash("WEST", "char")


def test_decimal_rendering_normalizes_equal():
    # '10.5' and '10.50' are the same NUMBER(_,2) value.
    assert value_hash("10.5", "num", 2) == value_hash("10.50", "num", 2)


def test_timestamp_separator_normalizes_equal():
    assert value_hash("2020-01-01T12:00:00", "ts") == \
           value_hash("2020-01-01 12:00:00", "ts")


def test_null_distinct_from_empty():
    assert value_hash(None, "str") != value_hash("", "str")


def test_canonical_null_sentinel():
    assert canonical(None, "int") == "\x00NULL\x00"


def test_bool_and_date_canonical():
    assert canonical("2020-05-01 09:00:00", "date") == "2020-05-01"
    assert canonical("true", "bool") == "1"
    assert canonical("0", "bool") == "0"
