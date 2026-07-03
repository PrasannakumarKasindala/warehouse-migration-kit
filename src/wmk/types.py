"""Translate legacy column types to the target warehouse -- correctly.

This is where migrations quietly go wrong. Three traps are handled explicitly:

1. **Oracle DATE carries a time component.** Mapping it to a Snowflake DATE
   silently truncates hours/minutes/seconds. Oracle DATE -> TIMESTAMP_NTZ.
   (Teradata DATE has no time, so under the teradata dialect DATE -> DATE.)

2. **CHAR(n) is blank-padded in Oracle, but not in Snowflake.** The data will
   look different after load unless you account for the padding -- the reconciler
   rtrims CHAR columns for exactly this reason (kind="char").

3. **NUMBER(p,s) precision/scale must be preserved**, or sums drift. NUMBER(p,0)
   is an integer; NUMBER(p,s>0) is a fixed decimal that must keep its scale.

Each translation yields the Snowflake DDL type, the local DuckDB load type used
by ``migrate.py``, a normalization ``kind`` used by ``reconcile.py``, and the
decimal scale where relevant.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PARAMS = re.compile(r"^\s*([A-Za-z0-9_ ]+?)\s*(?:\(([^)]*)\))?\s*$")


@dataclass(frozen=True)
class Translated:
    snowflake: str        # target warehouse DDL type
    duckdb: str           # local load type
    kind: str             # int|num|str|char|date|ts|bool|bytes
    scale: int = 0        # decimal scale, when kind == "num"
    note: str = ""        # migration caveat worth surfacing


def _parse(legacy: str) -> tuple[str, list[str]]:
    m = _PARAMS.match(legacy)
    if not m:
        return legacy.upper().strip(), []
    base = m.group(1).upper().strip()
    params = [p.strip() for p in (m.group(2) or "").split(",") if p.strip()]
    return base, params


def translate(legacy_type: str, dialect: str = "oracle") -> Translated:
    base, params = _parse(legacy_type)

    if base in ("NUMBER", "NUMERIC", "DECIMAL", "DEC"):
        p = int(params[0]) if params else 38
        s = int(params[1]) if len(params) > 1 else 0
        if s == 0:
            sf = f"NUMBER({p},0)"
            duck = "HUGEINT" if p > 18 else "BIGINT"
            return Translated(sf, duck, "int")
        return Translated(f"NUMBER({p},{s})", f"DECIMAL({min(p,38)},{s})", "num", s)

    if base in ("INTEGER", "INT", "SMALLINT", "BYTEINT"):
        return Translated("NUMBER(38,0)", "BIGINT", "int")

    if base in ("FLOAT", "REAL", "DOUBLE", "DOUBLE PRECISION",
                "BINARY_FLOAT", "BINARY_DOUBLE"):
        # Approximate types: keep as FLOAT, but reconcile with tolerance.
        return Translated("FLOAT", "DOUBLE", "num", 6,
                          note="approximate float; reconciled with tolerance")

    if base in ("VARCHAR2", "VARCHAR", "NVARCHAR2", "NVARCHAR", "STRING"):
        n = params[0] if params else None
        sf = f"VARCHAR({n})" if n else "VARCHAR"
        return Translated(sf, "VARCHAR", "str")

    if base in ("CHAR", "NCHAR"):
        n = params[0] if params else "1"
        return Translated(
            f"VARCHAR({n})", "VARCHAR", "char",
            note="Oracle CHAR is blank-padded; Snowflake VARCHAR is not "
                 "-- reconciler rtrims to compare",
        )

    if base in ("CLOB", "NCLOB", "LONG", "TEXT"):
        return Translated("VARCHAR", "VARCHAR", "str",
                          note="LOB mapped to VARCHAR (Snowflake max 16MB)")

    if base in ("DATE",):
        if dialect == "oracle":
            return Translated(
                "TIMESTAMP_NTZ", "TIMESTAMP", "ts",
                note="Oracle DATE carries time; DATE->DATE would truncate it",
            )
        return Translated("DATE", "DATE", "date")

    if base.startswith("TIMESTAMP"):
        return Translated("TIMESTAMP_NTZ", "TIMESTAMP", "ts")

    if base in ("BOOLEAN", "BOOL"):
        return Translated("BOOLEAN", "BOOLEAN", "bool")

    if base in ("BLOB", "RAW", "BINARY", "VARBINARY", "BYTEA"):
        return Translated("BINARY", "BLOB", "bytes")

    # Unknown: fail loudly rather than guess and silently corrupt the migration.
    raise ValueError(f"no translation rule for legacy type '{legacy_type}'")
