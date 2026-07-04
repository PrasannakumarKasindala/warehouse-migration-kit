"""Make a value from the source engine and the target engine hash *identically*.

Two engines render the same logical value differently: a blank-padded CHAR, a
decimal with or without trailing zeros, a date with or without a time part, a
NULL vs an empty string. A checksum that doesn't account for that reports drift
that isn't there (or, worse, agreement that isn't real).

The fix is a single canonicalizer, written once in Python and registered as a
UDF in *both* SQLite (source) and DuckDB (target). Because both engines call the
exact same function, their per-column checksums are comparable by construction,
while the SUM aggregation still happens inside each engine (so we don't drag
every row through Python for the aggregate). Column values are passed in already
cast to text; this function re-parses and canonicalizes them by declared kind.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation

_NULL = "\x00NULL\x00"


def canonical(value: object, kind: str, scale: int = 0) -> str:
    """Return a canonical string for a value of the given declared kind."""
    if value is None:
        return _NULL
    s = value if isinstance(value, str) else str(value)

    if kind == "char":
        # Oracle CHAR is blank-padded; strip trailing spaces so it matches the
        # unpadded target. An all-spaces value canonicalizes to empty.
        return s.rstrip(" ")
    if kind == "str":
        return s
    if kind == "int":
        try:
            return str(int(Decimal(s)))
        except (InvalidOperation, ValueError):
            return s
    if kind == "num":
        try:
            q = Decimal(1).scaleb(-scale) if scale else Decimal(1)
            return str(Decimal(s).quantize(q))
        except (InvalidOperation, ValueError):
            return s
    if kind == "date":
        return s[:10]                      # YYYY-MM-DD
    if kind == "ts":
        # Normalize 'YYYY-MM-DD HH:MM:SS' vs ISO 'T' separator and trailing .0.
        t = s.replace("T", " ")
        if "." in t:
            t = t.rstrip("0").rstrip(".")
        return t
    if kind == "bool":
        return "1" if s.strip().lower() in ("1", "true", "t", "yes", "y") else "0"
    return s


def value_hash(value: object, kind: str, scale: int = 0) -> int:
    """32-bit unsigned hash of the canonical form. Small enough that an in-engine
    SUM over millions of rows stays inside a signed 64-bit accumulator."""
    canon = canonical(value, kind, scale)
    return int.from_bytes(hashlib.md5(canon.encode("utf-8")).digest()[:4], "little")


def register(con, engine: str) -> None:
    """Register value_hash as ``wmk_hash(text, kind, scale)`` in the connection."""
    if engine == "sqlite":
        con.create_function("wmk_hash", 3, _sqlite_hash)
    elif engine == "duckdb":
        con.create_function(
            "wmk_hash", _duck_hash,
            ["VARCHAR", "VARCHAR", "BIGINT"], "BIGINT",
        )
    else:
        raise ValueError(f"unknown engine {engine}")


def _sqlite_hash(v, kind, scale):
    return value_hash(v, kind, int(scale))


def _duck_hash(v, kind, scale):
    return value_hash(v, kind, int(scale))
