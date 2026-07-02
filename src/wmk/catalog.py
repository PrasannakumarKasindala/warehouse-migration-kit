"""The source catalog: what the legacy schema *is*.

A migration is only as trustworthy as the schema you think you're migrating, so
the catalog is explicit and reviewable rather than sniffed at runtime. Each
column carries its **legacy** type verbatim (Oracle/Teradata style), its
nullability, and whether it's part of the primary key. The type translator
(``types.py``) turns those into target DDL; the reconciler (``reconcile.py``)
uses the declared kind to normalize values across engines.

YAML is parsed with PyYAML when present and a tiny built-in parser otherwise, so
the core has no hard third-party dependency for reading a catalog.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Column:
    name: str
    legacy_type: str                 # e.g. "NUMBER(10,2)", "VARCHAR2(50)", "CHAR(2)"
    nullable: bool = True
    pk: bool = False


@dataclass
class Table:
    name: str
    columns: list[Column]
    # Optional: a numeric column whose SUM is a business total worth reporting
    # (e.g. order amount) so drift can be framed in dollars.
    value_column: str | None = None

    @property
    def pk_columns(self) -> list[str]:
        return [c.name for c in self.columns if c.pk]

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)


@dataclass
class Catalog:
    tables: list[Table] = field(default_factory=list)

    def table(self, name: str) -> Table:
        for t in self.tables:
            if t.name == name:
                return t
        raise KeyError(name)


def from_dict(d: dict) -> Catalog:
    tables = []
    for t in d.get("tables", []):
        cols = []
        for c in t["columns"]:
            cols.append(Column(
                name=c["name"],
                legacy_type=str(c["type"]).strip(),
                nullable=bool(c.get("nullable", True)),
                pk=bool(c.get("pk", False)),
            ))
        tables.append(Table(
            name=t["name"], columns=cols, value_column=t.get("value_column")
        ))
    cat = Catalog(tables=tables)
    _validate(cat)
    return cat


def _validate(cat: Catalog) -> None:
    if not cat.tables:
        raise ValueError("catalog has no tables")
    for t in cat.tables:
        if not t.columns:
            raise ValueError(f"table {t.name} has no columns")
        if not t.pk_columns:
            raise ValueError(f"table {t.name} declares no primary key column(s)")
        if t.value_column and t.value_column not in {c.name for c in t.columns}:
            raise ValueError(
                f"table {t.name} value_column '{t.value_column}' is not a column"
            )


def load(path: str) -> Catalog:
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        import yaml
        data = yaml.safe_load(text)
    except ImportError:
        data = _mini_yaml(text)
    return from_dict(data)


def _mini_yaml(text: str) -> dict:
    """Parse the specific nested shape this catalog uses: a ``tables:`` list of
    mappings, each with a ``columns:`` list of ``{name,type,...}`` mappings.

    Not a general YAML parser -- it exists so the core has no required deps.
    """
    tables: list[dict] = []
    cur_table: dict | None = None
    cur_col: dict | None = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if line == "tables:":
            continue
        if line.startswith("- name:") and indent <= 2:
            cur_table = {"name": _val(line.split(":", 1)[1]), "columns": []}
            cur_col = None
            tables.append(cur_table)
        elif line == "columns:":
            cur_col = None
        elif line.startswith("- name:") and cur_table is not None:
            cur_col = {"name": _val(line.split(":", 1)[1])}
            cur_table["columns"].append(cur_col)
        elif ":" in line and cur_table is not None:
            key, val = line.split(":", 1)
            key, val = key.strip(), _val(val)
            target = cur_col if cur_col is not None else cur_table
            if key in ("pk", "nullable"):
                target[key] = val.lower() in ("true", "yes", "1")
            else:
                target[key] = val
    return {"tables": tables}


def _val(s: str) -> str:
    return s.strip().strip("'\"")
