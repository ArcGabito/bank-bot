"""Informe de conciliación en Excel y control de continuidad de saldos."""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

_AMOUNT = "#,##0.00"
_DATE = "dd/mm/yyyy"
_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")


def _sheet(
    wb: Workbook,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    amount_cols: set[int],
    date_cols: set[int],
) -> None:
    sheet = wb.create_sheet(title)
    for c, header in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=c, value=header)
        cell.font, cell.fill = _HEADER_FONT, _HEADER_FILL
        sheet.column_dimensions[get_column_letter(c)].width = (
            14 if c in amount_cols | date_cols else 24
        )
    for r, values in enumerate(rows, start=2):
        for c, value in enumerate(values, start=1):
            cell = sheet.cell(row=r, column=c, value=value)
            if c in amount_cols and value is not None:
                cell.value = int(value) / 100
                cell.number_format = _AMOUNT
            elif c in date_cols and value is not None:
                cell.number_format = _DATE
    sheet.freeze_panes = "A2"
    if rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"


def balance_continuity(statements: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Por cuenta y en orden: ¿el saldo inicial de cada extracto es el final del anterior?

    Un salto indica un extracto que falta o movimientos que no se importaron.
    """
    findings: list[dict[str, Any]] = []
    previous: dict[str, dict[str, Any]] = {}
    for st in sorted(
        statements, key=lambda s: (s["account"], s["period_start"] or s["imported_at"], s["id"])
    ):
        prior = previous.get(st["account"])
        status = "ok"
        detail = None
        if (
            prior
            and prior["closing_balance_cents"] is not None
            and st["opening_balance_cents"] is not None
        ):
            gap = int(st["opening_balance_cents"]) - int(prior["closing_balance_cents"])
            if gap:
                status = "salto"
                detail = (
                    f"El saldo inicial ({st['opening_balance_cents'] / 100:.2f}) no es el final del extracto "
                    f"anterior ({prior['closing_balance_cents'] / 100:.2f}): diferencia {gap / 100:.2f}"
                )
        findings.append({**st, "continuity": status, "detail": detail})
        previous[st["account"]] = st
    return findings


def reconciliation_xlsx(
    data: dict[str, list[dict[str, Any]]],
    *,
    month: str,
    account: str | None,
    balances: Sequence[dict[str, Any]],
) -> bytes:
    wb = Workbook()
    summary = wb.active
    assert summary is not None
    summary.title = "Resumen"
    matched_ids = {r["id"] for r in data["matched"]}
    pending = data["pending"]
    lines = [
        ("Conciliación bancaria", f"{month}{' · cuenta ' + account if account else ''}"),
        ("Movimientos conciliados", len(matched_ids)),
        ("Movimientos pendientes", len(pending)),
        (
            "Abonos pendientes",
            sum(int(r["amount_cents"]) for r in pending if r["amount_cents"] > 0) / 100,
        ),
        (
            "Cargos pendientes",
            sum(int(r["amount_cents"]) for r in pending if r["amount_cents"] < 0) / 100,
        ),
        (
            "Cuentas por cobrar abiertas",
            sum(
                int(r["open_amount_cents"]) for r in data["open_items"] if r["kind"] == "receivable"
            )
            / 100,
        ),
        (
            "Cuentas por pagar abiertas",
            sum(int(r["open_amount_cents"]) for r in data["open_items"] if r["kind"] == "payable")
            / 100,
        ),
        ("Extractos con saltos de saldo", sum(1 for b in balances if b["continuity"] != "ok")),
    ]
    for r, (label, value) in enumerate(lines, start=1):
        summary.cell(row=r, column=1, value=label).font = _HEADER_FONT
        cell = summary.cell(row=r, column=2, value=value)
        if isinstance(value, float):
            cell.number_format = _AMOUNT
    summary.column_dimensions["A"].width = 32
    summary.column_dimensions["B"].width = 28

    _sheet(
        wb,
        "Conciliados",
        [
            "Mov.",
            "Cuenta",
            "Fecha",
            "Importe",
            "Moneda",
            "Descripción",
            "Operación",
            "Documento",
            "Contraparte",
            "Aplicado",
            "Regla",
            "Confianza",
            "Confirmó",
        ],
        [
            [
                r["id"],
                r["account"],
                r["booking_date"],
                r["amount_cents"],
                r["currency"],
                r["description"],
                r["operation_number"],
                r["document_number"],
                r["counterparty"],
                r["item_amount_cents"],
                r["rule"],
                r["confidence"],
                r["decided_by"],
            ]
            for r in data["matched"]
        ],
        {4, 10},
        {3},
    )
    _sheet(
        wb,
        "Pendientes banco",
        ["Mov.", "Cuenta", "Fecha", "Importe", "Moneda", "Descripción", "Operación", "Estado"],
        [
            [
                r["id"],
                r["account"],
                r["booking_date"],
                r["amount_cents"],
                r["currency"],
                r["description"],
                r["operation_number"],
                r["status"],
            ]
            for r in pending
        ],
        {4},
        {3},
    )
    _sheet(
        wb,
        "Partidas abiertas",
        [
            "Partida",
            "Tipo",
            "Documento",
            "Contraparte",
            "RUC",
            "Emisión",
            "Vencimiento",
            "Moneda",
            "Importe",
            "Pendiente",
            "Estado",
            "Origen",
        ],
        [
            [
                r["id"],
                "por cobrar" if r["kind"] == "receivable" else "por pagar",
                r["document_number"],
                r["counterparty"],
                r["counterparty_tax_id"],
                r["issue_date"],
                r["due_date"],
                r["currency"],
                r["amount_cents"],
                r["open_amount_cents"],
                r["status"],
                r["source"],
            ]
            for r in data["open_items"]
        ],
        {9, 10},
        {6, 7},
    )
    _sheet(
        wb,
        "Saldos",
        [
            "Extracto",
            "Cuenta",
            "Desde",
            "Hasta",
            "Saldo inicial",
            "Saldo final",
            "Movimientos",
            "Continuidad",
            "Detalle",
        ],
        [
            [
                b["file_name"],
                b["account"],
                b["period_start"],
                b["period_end"],
                b["opening_balance_cents"],
                b["closing_balance_cents"],
                b["transactions"],
                b["continuity"],
                b["detail"],
            ]
            for b in balances
        ],
        {5, 6},
        {3, 4},
    )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
