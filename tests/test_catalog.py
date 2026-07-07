import pytest

from wmk.catalog import from_dict, load


def _good():
    return {"tables": [{
        "name": "orders", "value_column": "amount",
        "columns": [
            {"name": "order_id", "type": "NUMBER(12,0)", "pk": True, "nullable": False},
            {"name": "amount", "type": "NUMBER(12,2)"},
        ],
    }]}


def test_from_dict_ok():
    cat = from_dict(_good())
    t = cat.table("orders")
    assert t.pk_columns == ["order_id"]
    assert t.value_column == "amount"


def test_requires_primary_key():
    d = {"tables": [{"name": "t", "columns": [{"name": "x", "type": "NUMBER(1,0)"}]}]}
    with pytest.raises(ValueError):
        from_dict(d)


def test_value_column_must_exist():
    d = _good()
    d["tables"][0]["value_column"] = "nope"
    with pytest.raises(ValueError):
        from_dict(d)


def test_mini_yaml_parser(tmp_path):
    p = tmp_path / "c.yml"
    p.write_text(
        "tables:\n"
        "  - name: orders\n"
        "    value_column: amount\n"
        "    columns:\n"
        "      - name: order_id\n"
        "        type: NUMBER(12,0)\n"
        "        pk: true\n"
        "        nullable: false\n"
        "      - name: amount\n"
        "        type: NUMBER(12,2)\n"
    )
    cat = load(str(p))
    t = cat.table("orders")
    assert t.pk_columns == ["order_id"]
    assert t.column("amount").legacy_type == "NUMBER(12,2)"


def test_mini_yaml_direct():
    # Exercise the no-PyYAML fallback parser directly.
    from wmk.catalog import _mini_yaml, from_dict
    text = (
        "tables:\n"
        "  - name: t\n"
        "    columns:\n"
        "      - name: id\n"
        "        type: NUMBER(5,0)\n"
        "        pk: true\n"
    )
    cat = from_dict(_mini_yaml(text))
    assert cat.table("t").pk_columns == ["id"]
