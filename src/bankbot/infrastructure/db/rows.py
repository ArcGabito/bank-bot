"""Conversión de filas de SQL Server a dict."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

Row = dict[str, Any]


def as_row(mapping: Any) -> Row:
    """DATETIME2 (UTC, sin zona) → datetime con zona UTC; DECIMAL → float.

    Los importes van en céntimos (BIGINT): los DECIMAL son tasas y confianzas.
    """
    row: Row = {}
    for key, value in mapping.items():
        if isinstance(value, datetime) and value.tzinfo is None:
            row[key] = value.replace(tzinfo=UTC)
        elif isinstance(value, Decimal):
            row[key] = float(value)
        else:
            row[key] = value
    return row


def rows(result: Any) -> list[Row]:
    return [as_row(r._mapping) for r in result]


def first(result: Any) -> Row | None:
    row = result.first()
    return as_row(row._mapping) if row is not None else None
