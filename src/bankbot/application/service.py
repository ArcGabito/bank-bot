"""Casos de uso de BankBot: importar extractos y partidas, conciliar, revisar e informar."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from bankbot.config import Config
from bankbot.domain.matching import Proposal, propose_matches
from bankbot.domain.models import ItemKind, TxStatus, compact, normalize_text
from bankbot.errors import BankBotError, ConfigError, DocumentReadError, error_message
from bankbot.infrastructure.db.repository import Repository
from bankbot.infrastructure.parsers import (
    SUPPORTED_EXTENSIONS,
    _parse_date,
    _read_rows,
    parse_statement_file,
)
from bankbot.money import format_cents, to_cents

#: Categorías para movimientos sin partida abierta.
CATEGORIES = (
    "itf",
    "comision_bancaria",
    "intereses",
    "impuestos",
    "transferencia_propia",
    "planilla",
    "detraccion",
    "otro",
)


class ReviewError(BankBotError):
    code = "REVIEW_ERROR"
    exit_code = 2


@dataclass
class ImportSummary:
    files: int = 0
    statements: int = 0
    already_imported: int = 0
    transactions: int = 0
    new_transactions: int = 0
    failed: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)
    balance_warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MatchSummary:
    candidates: int = 0
    proposed: int = 0
    confirmed: int = 0
    classified: int = 0
    unmatched: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Service:
    repo: Repository
    config: Config
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("bankbot"))

    # --- Extractos ---------------------------------------------------------------

    def import_statement(
        self, path: Path, *, account: str | None = None, user: str | None = None
    ) -> ImportSummary:
        summary = ImportSummary(files=1)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            statements = parse_statement_file(
                path,
                account=account or self.config.default_account,
                default_currency=self.config.default_currency,
            )
        except (DocumentReadError, ConfigError) as error:
            summary.failed = 1
            summary.failures.append({"file": str(path), "message": error.message})
            return summary
        for statement in statements:
            if self.repo.find_statement(sha, statement.account):
                summary.already_imported += 1
                continue
            difference = statement.balance_difference()
            if difference:
                summary.balance_warnings.append(
                    f"{path.name} ({statement.account}): saldo inicial + movimientos no da el saldo final "
                    f"(diferencia {format_cents(difference)}); puede faltar una página del extracto"
                )
            _, new = self.repo.save_statement(statement, sha256=sha, file_name=path.name, user=user)
            summary.statements += 1
            summary.transactions += len(statement.transactions)
            summary.new_transactions += new
        return summary

    def import_folder(
        self, folder: Path, *, recursive: bool = True, user: str | None = None
    ) -> ImportSummary:
        total = ImportSummary()
        iterator = folder.rglob("*") if recursive else folder.iterdir()
        for path in sorted(
            p for p in iterator if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ):
            if "partidas" in {part.lower() for part in path.relative_to(folder).parts[:-1]}:
                continue  # Las partidas abiertas van en su propia subcarpeta.
            part = self.import_statement(path, user=user)
            for name, value in part.as_dict().items():
                current = getattr(total, name)
                setattr(total, name, current + value)
        return total

    # --- Partidas abiertas -------------------------------------------------------

    def upsert_open_items(self, items: Iterable[dict[str, Any]], *, source: str) -> dict[str, int]:
        counts = {"inserted": 0, "updated": 0, "unchanged": 0}
        for raw in items:
            item = normalize_open_item(
                raw, source=source, default_currency=self.config.default_currency
            )
            counts[self.repo.upsert_open_item(item)] += 1
        return counts

    def import_open_items_file(self, path: Path, *, source: str = "archivo") -> dict[str, int]:
        return self.upsert_open_items(read_open_items(path), source=source)

    # --- Conciliación -------------------------------------------------------------

    def run_matching(self, *, user: str = "bankbot") -> MatchSummary:
        transactions = self.repo.transactions_for_matching()
        proposals = propose_matches(
            transactions,
            self.repo.open_items(),
            tolerance_cents=self.config.matching.tolerance_cents,
            date_window_days=self.config.matching.date_window_days,
            max_group_size=self.config.matching.max_group_size,
            rejected=self.repo.rejected_sets(),
        )
        summary = MatchSummary(candidates=len(transactions))
        for proposal in proposals:
            if proposal.confidence >= self.config.matching.auto_confirm:
                self._confirm_new(proposal, user=user)
                if proposal.category:
                    summary.classified += 1
                else:
                    summary.confirmed += 1
            else:
                with self.repo.transaction() as tx:
                    tx.insert_match(proposal, status="proposed")
                    tx.set_transaction_status(proposal.transaction_id, TxStatus.PROPOSED)
                summary.proposed += 1
        summary.unmatched = summary.candidates - len(proposals)
        return summary

    def _confirm_new(self, proposal: Proposal, *, user: str, note: str | None = None) -> int:
        with self.repo.transaction() as tx:
            match_id = tx.insert_match(proposal, status="confirmed", user=user)
            for item_id, amount in proposal.items:
                tx.apply_payment(item_id, amount)
            status = TxStatus.CLASSIFIED if proposal.category else TxStatus.MATCHED
            tx.set_transaction_status(
                proposal.transaction_id, status, category=proposal.category, note=note
            )
            tx.audit(
                "match",
                match_id,
                "auto_confirm" if user == "bankbot" else "confirm",
                user,
                proposal.explanation,
            )
        return match_id

    def _require_match(self, match_id: int, status: str) -> dict[str, Any]:
        match = self.repo.get_match(match_id)
        if not match:
            raise ReviewError(f"No existe la conciliación #{match_id}")
        if match["status"] != status:
            raise ReviewError(f"La conciliación #{match_id} está {match['status']}, no {status}")
        return match

    def confirm(self, match_id: int, *, user: str, note: str | None = None) -> dict[str, Any]:
        match = self._require_match(match_id, "proposed")
        with self.repo.transaction() as tx:
            items = tx.get_open_items([i["open_item_id"] for i in match["items"]])
            for item in match["items"]:
                current = next(r for r in items if r["id"] == item["open_item_id"])
                if int(current["open_amount_cents"]) < int(item["amount_cents"]):
                    raise ReviewError(
                        f"{current['document_number']} ya no tiene ese saldo pendiente: rechaza la propuesta "
                        "y vuelve a conciliar"
                    )
                tx.apply_payment(item["open_item_id"], int(item["amount_cents"]))
            tx.set_match_status(match_id, "confirmed", user=user, note=note)
            status = TxStatus.CLASSIFIED if match["category"] else TxStatus.MATCHED
            tx.set_transaction_status(
                match["transaction_id"], status, category=match["category"], note=note
            )
            tx.audit("match", match_id, "confirm", user, note)
        return {"match_id": match_id, "status": "confirmed"}

    def reject(self, match_id: int, *, user: str, note: str | None = None) -> dict[str, Any]:
        match = self._require_match(match_id, "proposed")
        with self.repo.transaction() as tx:
            tx.set_match_status(match_id, "rejected", user=user, note=note)
            tx.set_transaction_status(match["transaction_id"], TxStatus.UNMATCHED)
            tx.audit("match", match_id, "reject", user, note)
        return {"match_id": match_id, "status": "rejected"}

    def undo(self, match_id: int, *, user: str, note: str | None = None) -> dict[str, Any]:
        """Deshace una conciliación confirmada: la partida recupera su saldo pendiente."""
        if not (note or "").strip():
            raise ReviewError("Indica el motivo para deshacer una conciliación confirmada")
        match = self._require_match(match_id, "confirmed")
        with self.repo.transaction() as tx:
            for item in match["items"]:
                tx.apply_payment(item["open_item_id"], -int(item["amount_cents"]))
            tx.set_match_status(match_id, "undone", user=user, note=note)
            tx.set_transaction_status(match["transaction_id"], TxStatus.UNMATCHED)
            tx.audit("match", match_id, "undo", user, note)
        return {"match_id": match_id, "status": "undone"}

    def manual_match(
        self, transaction_id: int, item_ids: Sequence[int], *, user: str, note: str | None = None
    ) -> dict[str, Any]:
        """Concilia a mano: el importe se reparte entre las partidas en el orden indicado."""
        transaction = self.repo.get_transaction(transaction_id)
        if not transaction:
            raise ReviewError(f"No existe el movimiento #{transaction_id}")
        if transaction["status"] not in (TxStatus.UNMATCHED, TxStatus.PROPOSED):
            raise ReviewError(f"El movimiento #{transaction_id} ya está {transaction['status']}")
        items = {r["id"]: r for r in self.repo.get_open_items(item_ids)}
        if len(items) != len(set(item_ids)) or not items:
            raise ReviewError("Alguna de las partidas indicadas no existe")
        remaining = abs(int(transaction["amount_cents"]))
        allocation: list[tuple[int, int]] = []
        for item_id in item_ids:
            item = items[item_id]
            if item["status"] not in ("open", "partial"):
                raise ReviewError(f"{item['document_number']} no está pendiente ({item['status']})")
            if item["currency"] != transaction["currency"]:
                raise ReviewError(
                    f"{item['document_number']} está en {item['currency']} y el movimiento en {transaction['currency']}"
                )
            sign = 1 if item["kind"] == ItemKind.RECEIVABLE else -1
            if sign * int(transaction["amount_cents"]) <= 0:
                raise ReviewError(
                    f"{item['document_number']}: un abono paga cuentas por cobrar y un cargo cuentas por pagar"
                )
            amount = min(remaining, int(item["open_amount_cents"]))
            if amount > 0:
                allocation.append((item_id, amount))
                remaining -= amount
        self._discard_proposals(transaction_id, user=user)
        proposal = Proposal(
            transaction_id,
            "manual",
            1.0,
            "Conciliación manual" + (f" (sobran {format_cents(remaining)})" if remaining else ""),
            allocation,
        )
        match_id = self._confirm_new(proposal, user=user, note=note)
        return {"match_id": match_id, "status": "confirmed", "unallocated_cents": remaining}

    def classify(
        self, transaction_id: int, category: str, *, user: str, note: str | None = None
    ) -> dict[str, Any]:
        if category not in CATEGORIES:
            raise ReviewError(f"Categoría desconocida: {category} (usa {', '.join(CATEGORIES)})")
        transaction = self.repo.get_transaction(transaction_id)
        if not transaction:
            raise ReviewError(f"No existe el movimiento #{transaction_id}")
        if transaction["status"] == TxStatus.MATCHED:
            raise ReviewError("El movimiento ya está conciliado: deshaz la conciliación primero")
        self._discard_proposals(transaction_id, user=user)
        match_id = self._confirm_new(
            Proposal(
                transaction_id,
                "manual_categoria",
                1.0,
                f"Clasificado como {category}",
                category=category,
            ),
            user=user,
            note=note,
        )
        return {"match_id": match_id, "status": "classified", "category": category}

    def _discard_proposals(self, transaction_id: int, *, user: str) -> None:
        for match in self.repo.list_matches("proposed", limit=1000):
            if match["transaction_id"] == transaction_id:
                self.repo.set_match_status(
                    match["id"], "rejected", user=user, note="reemplazada por una decisión manual"
                )

    # --- Integración con InvoiceBot ------------------------------------------------

    def sync_invoicebot(self, client: Any, months: Sequence[str]) -> dict[str, int]:
        """Facturas aprobadas o válidas de InvoiceBot como cuentas por pagar.

        El neto se paga al proveedor y la detracción se deposita en el Banco de la
        Nación: son dos partidas distintas.
        """
        items: list[dict[str, Any]] = []
        for month in months:
            for row in client.export_rows(month):
                items.extend(invoice_to_open_items(row))
        return self.upsert_open_items(items, source="invoicebot")


# --- Lectura de partidas abiertas (CSV / Excel del ERP) ---------------------------------

_ITEM_COLUMNS: dict[str, tuple[str, ...]] = {
    "external_id": ("ID", "ID EXTERNO", "CODIGO", "ID PARTIDA"),
    "kind": ("TIPO", "TIPO PARTIDA", "CLASE"),
    "document_number": (
        "DOCUMENTO",
        "NUMERO",
        "NRO DOCUMENTO",
        "COMPROBANTE",
        "FACTURA",
        "SERIE NUMERO",
    ),
    "counterparty": (
        "CLIENTE PROVEEDOR",
        "CONTRAPARTE",
        "RAZON SOCIAL",
        "CLIENTE",
        "PROVEEDOR",
        "NOMBRE",
    ),
    "counterparty_tax_id": ("RUC", "RUC DNI", "DOCUMENTO IDENTIDAD", "NRO DOC IDENTIDAD"),
    "issue_date": ("EMISION", "FECHA EMISION", "FECHA DE EMISION", "FECHA"),
    "due_date": ("VENCIMIENTO", "FECHA VENCIMIENTO", "FECHA DE VENCIMIENTO"),
    "currency": ("MONEDA",),
    "amount": ("SALDO", "IMPORTE PENDIENTE", "PENDIENTE", "IMPORTE", "TOTAL", "MONTO"),
    "reference": ("REFERENCIA", "PEDIDO", "ORDEN", "OC"),
}


def read_open_items(path: Path) -> list[dict[str, Any]]:
    rows = _read_rows(path)
    header = -1
    for position, row in enumerate(rows[:20]):
        names = [normalize_text(str(c)) if c is not None else "" for c in row]
        columns: dict[str, int] = {}
        for name, synonyms in _ITEM_COLUMNS.items():
            for synonym in synonyms:
                if synonym in names and names.index(synonym) not in columns.values():
                    columns[name] = names.index(synonym)
                    break
        if {"document_number", "amount"} <= columns.keys():
            header = position
            break
    if header < 0:
        raise DocumentReadError(
            "No se reconocieron las columnas (se necesitan al menos Documento e Importe/Saldo)"
        )
    items = []
    for row in rows[header + 1 :]:
        values = {name: row[i] if i < len(row) else None for name, i in columns.items()}
        if not values.get("document_number") or values.get("amount") in (None, ""):
            continue
        items.append(values)
    return items


def normalize_open_item(
    raw: dict[str, Any], *, source: str, default_currency: str
) -> dict[str, Any]:
    document = str(raw.get("document_number") or "").strip()
    if not document:
        raise ReviewError("Cada partida necesita document_number")
    amount_value = raw.get("amount_cents")
    if amount_value is None:
        value = raw.get("amount")
        amount_value = to_cents(f"{value:.2f}" if isinstance(value, float) else value)
    amount = abs(int(amount_value or 0))
    if amount <= 0:
        raise ReviewError(f"{document}: importe no válido")
    kind_text = normalize_text(str(raw.get("kind") or ""))
    if kind_text in ("PAYABLE", "PAGAR", "POR PAGAR", "CXP", "PROVEEDOR", "COMPRA"):
        kind = ItemKind.PAYABLE
    elif kind_text in ("", "RECEIVABLE", "COBRAR", "POR COBRAR", "CXC", "CLIENTE", "VENTA"):
        kind = ItemKind.RECEIVABLE
    else:
        raise ReviewError(
            f"{document}: tipo de partida desconocido {raw.get('kind')!r} (usa cobrar o pagar)"
        )
    tax_id = re.sub(r"\D", "", str(raw.get("counterparty_tax_id") or "")) or None
    currency_text = str(raw.get("currency") or default_currency).strip().upper()
    currency = {"S/": "PEN", "SOLES": "PEN", "US$": "USD", "$": "USD", "DOLARES": "USD"}.get(
        currency_text, currency_text
    )

    def as_date(value: Any) -> date | None:
        return value if isinstance(value, date) else _parse_date(value)

    return {
        "source": source,
        "external_id": str(raw.get("external_id") or f"{kind}:{compact(document)}:{tax_id or ''}")[
            :100
        ],
        "kind": kind,
        "document_number": document,
        "counterparty": (str(raw.get("counterparty")).strip() or None)
        if raw.get("counterparty")
        else None,
        "counterparty_tax_id": tax_id,
        "issue_date": as_date(raw.get("issue_date")),
        "due_date": as_date(raw.get("due_date")),
        "currency": currency,
        "amount_cents": amount,
        "reference": (str(raw.get("reference")).strip() or None) if raw.get("reference") else None,
    }


def invoice_to_open_items(row: dict[str, str]) -> list[dict[str, Any]]:
    """Una fila de la exportación CSV de InvoiceBot → partidas por pagar (neto y detracción)."""
    number = (
        "-".join(p for p in (row.get("series"), row.get("number")) if p) or row.get("number") or ""
    )
    if not number or row.get("review_status") == "rejected":
        return []
    total = to_cents(row.get("net_payable") or row.get("total") or "0") or 0
    common = {
        "kind": ItemKind.PAYABLE,
        "counterparty": row.get("supplier_name") or None,
        "counterparty_tax_id": row.get("supplier_ruc") or row.get("supplier_tax_id") or None,
        "issue_date": row.get("issue_date") or None,
        "due_date": row.get("due_date") or row.get("issue_date") or None,
    }
    items = []
    if total > 0:
        items.append(
            {
                **common,
                "external_id": f"invoice:{row['invoice_id']}",
                "document_number": number,
                "currency": row.get("currency") or "PEN",
                "amount_cents": total,
            }
        )
    detraction = to_cents(row.get("detraction_amount") or "0") or 0
    if detraction > 0:
        items.append(
            {
                **common,
                "external_id": f"invoice:{row['invoice_id']}:detraccion",
                "document_number": f"{number}-DET",
                "counterparty": "Banco de la Nación (detracción)",
                "counterparty_tax_id": None,
                "currency": "PEN",
                "amount_cents": detraction,
                "reference": row.get("detraction_account") or None,
            }
        )
    return items


class InvoiceBotClient:
    """Lee las facturas de InvoiceBot por su API (exportación CSV)."""

    def __init__(self, url: str, api_key: str, *, client: Any = None):
        import httpx

        self.url = url.rstrip("/")
        self.http = client or httpx.Client(timeout=60)
        self.headers = {"authorization": f"Bearer {api_key}"}

    def export_rows(self, month: str) -> list[dict[str, str]]:
        res = self.http.get(
            f"{self.url}/api/v1/exports",
            params={"month": month, "format": "csv"},
            headers=self.headers,
        )
        if res.status_code >= 400:
            raise BankBotError(f"InvoiceBot respondió {res.status_code}: {res.text[:200]}")
        return list(csv.DictReader(io.StringIO(res.content.decode("utf-8-sig"))))


def previous_months(today: str, count: int) -> list[str]:
    year, month = int(today[:4]), int(today[5:7])
    result = []
    for _ in range(count):
        result.append(f"{year}-{month:02d}")
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return result


def describe_error(error: BaseException) -> str:
    return error_message(error)
