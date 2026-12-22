"""Declarative validation policies, without accepting arbitrary SQL."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
CHECK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"{field} must be a simple PostgreSQL identifier (1–63 ASCII characters)")
    return value


def _columns(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        raise ValueError(f"{field} must contain 1–32 column names")
    columns = tuple(_identifier(column, field) for column in value)
    if len(set(columns)) != len(columns):
        raise ValueError(f"{field} must not contain duplicates")
    return columns


@dataclass(frozen=True)
class Check:
    name: str
    schema: str
    table: str
    columns: tuple[str, ...]
    order_by: tuple[str, ...]
    min_rows: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "schema": self.schema,
            "table": self.table,
            "columns": list(self.columns),
            "order_by": list(self.order_by),
            "min_rows": self.min_rows,
        }

    def copy_query(self) -> str:
        # Quote each independently validated identifier; no raw SQL expressions.
        def quote(value: str) -> str:
            return '"' + _identifier(value, "identifier") + '"'

        # Sorting by text under C collation is stable across the two lab servers.
        # Extra selected columns break ties; identical rows may occur in any order.
        order = self.order_by + tuple(c for c in self.columns if c not in self.order_by)
        sort = ", ".join(f'({quote(c)}::text) COLLATE "C" NULLS LAST' for c in order)
        columns = ", ".join(quote(c) for c in self.columns)
        return (
            f"COPY (SELECT {columns} FROM {quote(self.schema)}.{quote(self.table)} "
            f"ORDER BY {sort}) TO STDOUT WITH (FORMAT CSV, ENCODING 'UTF8')"
        )


@dataclass(frozen=True)
class Policy:
    checks: tuple[Check, ...]

    def to_dict(self) -> dict:
        return {"schema_version": 1, "checks": [check.to_dict() for check in self.checks]}


def parse_policy(data: object) -> Policy:
    if not isinstance(data, dict) or set(data) != {"schema_version", "checks"}:
        raise ValueError("Policy must contain schema_version and checks")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported policy schema version")
    raw_checks = data["checks"]
    if not isinstance(raw_checks, list) or not 1 <= len(raw_checks) <= 50:
        raise ValueError("Policy must contain 1–50 validation checks")
    required = {"name", "schema", "table", "columns", "order_by"}
    seen = set()
    checks = []
    for raw in raw_checks:
        if not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - required - {"min_rows"}:
            raise ValueError("Invalid check fields; expected name, schema, table, columns, order_by and optional min_rows")
        name = raw["name"]
        if not isinstance(name, str) or not CHECK_NAME.fullmatch(name) or name in seen:
            raise ValueError("Check names must be unique and contain 1–64 letters, digits, hyphens or underscores")
        seen.add(name)
        schema = _identifier(raw["schema"], "schema")
        if schema.lower().startswith("pg_") or schema.lower() == "information_schema":
            raise ValueError("System schemas are not supported by validation policies")
        table = _identifier(raw["table"], "table")
        columns = _columns(raw["columns"], "columns")
        order = _columns(raw["order_by"], "order_by")
        if not set(order) <= set(columns):
            raise ValueError("order_by columns must also appear in columns")
        min_rows = raw.get("min_rows", 0)
        if type(min_rows) is not int or min_rows < 0:
            raise ValueError("min_rows must be a nonnegative integer")
        checks.append(Check(name, schema, table, columns, order, min_rows))
    return Policy(tuple(checks))


def load_policy(path: Path) -> Policy:
    return parse_policy(json.loads(path.read_text(encoding="utf-8")))
