import json

from wmk.__main__ import main


def _gen(tmp_path, capsys):
    rc = main(["generate", str(tmp_path / "d"), "--customers", "200",
               "--orders", "800", "--products", "50"])
    capsys.readouterr()
    assert rc == 0
    return str(tmp_path / "d" / "source.sqlite"), str(tmp_path / "d" / "catalog.yml")


def test_faithful_flow_exits_0(tmp_path, capsys):
    src, cat = _gen(tmp_path, capsys)
    target = str(tmp_path / "t.duckdb")
    assert main(["migrate", "--catalog", cat, "--source", src, "--target", target]) == 0
    capsys.readouterr()
    rc = main(["reconcile", "--catalog", cat, "--source", src, "--target", target,
               "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["verdict"] == "parity"


def test_broken_flow_exits_1(tmp_path, capsys):
    src, cat = _gen(tmp_path, capsys)
    target = str(tmp_path / "bad.duckdb")
    main(["migrate", "--catalog", cat, "--source", src, "--target", target,
          "--break-mode", "round_money"])
    capsys.readouterr()
    rc = main(["reconcile", "--catalog", cat, "--source", src, "--target", target,
               "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["verdict"] == "drift"
    assert payload["total_value_drift"] > 0


def test_translate_ddl_flags_gotchas(tmp_path, capsys):
    _src, cat = _gen(tmp_path, capsys)
    rc = main(["translate-ddl", "--catalog", cat])
    out = capsys.readouterr().out
    assert rc == 0
    assert "TIMESTAMP_NTZ" in out          # Oracle DATE -> TIMESTAMP_NTZ
    assert "blank-padded" in out           # CHAR padding note


def test_missing_source_exits_3(tmp_path, capsys):
    _src, cat = _gen(tmp_path, capsys)
    rc = main(["reconcile", "--catalog", cat, "--source",
               str(tmp_path / "nope.sqlite"), "--target", str(tmp_path / "x.duckdb")])
    assert rc == 3
