"""Movimientos bancarios, extractos y partidas abiertas (cuentas por cobrar y por pagar)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date


class TxStatus:
    UNMATCHED = "unmatched"
    PROPOSED = "proposed"
    MATCHED = "matched"
    #: Comisión, ITF, intereses… sin partida abierta.
    CLASSIFIED = "classified"
    IGNORED = "ignored"


class ItemKind:
    #: Cuenta por cobrar: se espera un abono (movimiento positivo).
    RECEIVABLE = "receivable"
    #: Cuenta por pagar: se espera un cargo (movimiento negativo).
    PAYABLE = "payable"


class ItemStatus:
    OPEN = "open"
    PARTIAL = "partial"
    PAID = "paid"
    CANCELLED = "cancelled"


def normalize_text(value: str | None) -> str:
    """Mayúsculas sin tildes ni signos: "Pago Fact. F001-123" → "PAGO FACT F001 123"."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFD", value)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]+", " ", plain.upper()).strip()


def compact(value: str | None) -> str:
    """Solo letras y dígitos: "F001-00000123" → "F00100000123"."""
    return normalize_text(value).replace(" ", "")


@dataclass
class BankTransaction:
    account: str
    booking_date: date
    amount_cents: int
    currency: str
    description: str
    value_date: date | None = None
    reference: str | None = None
    operation_number: str | None = None
    balance_cents: int | None = None
    #: Posición entre los movimientos idénticos del mismo día.
    sequence: int = 0

    @property
    def text(self) -> str:
        parts = (self.description, self.reference, self.operation_number)
        return normalize_text(" ".join(p for p in parts if p))

    def fingerprint(self) -> str:
        """Identidad estable: reimportar un extracto (o uno que se superpone) no duplica.

        Con número de operación se usa este; sin él, la descripción y la posición
        entre los movimientos idénticos del mismo día.
        """
        parts = [
            compact(self.account),
            self.booking_date.isoformat(),
            str(self.amount_cents),
            self.currency,
        ]
        if self.operation_number:
            parts.append("OP:" + compact(self.operation_number))
        else:
            parts += ["D:" + normalize_text(self.description), f"N:{self.sequence}"]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()


@dataclass
class Statement:
    account: str
    currency: str
    format: str
    transactions: list[BankTransaction] = field(default_factory=list)
    opening_balance_cents: int | None = None
    closing_balance_cents: int | None = None
    period_start: date | None = None
    period_end: date | None = None
    bank: str | None = None

    def finish(self) -> Statement:
        """Completa el periodo y numera los movimientos idénticos del mismo día."""
        if self.transactions:
            dates = [t.booking_date for t in self.transactions]
            self.period_start = self.period_start or min(dates)
            self.period_end = self.period_end or max(dates)
        seen: dict[tuple[object, ...], int] = {}
        for tx in self.transactions:
            key = (tx.booking_date, tx.amount_cents, normalize_text(tx.description))
            tx.sequence = seen.get(key, 0)
            seen[key] = tx.sequence + 1
        return self

    def balance_difference(self) -> int | None:
        """Saldo inicial + movimientos − saldo final: 0 si el extracto está completo."""
        if self.opening_balance_cents is None or self.closing_balance_cents is None:
            return None
        total = sum(t.amount_cents for t in self.transactions)
        return self.opening_balance_cents + total - self.closing_balance_cents


@dataclass
class OpenItem:
    id: int
    kind: str
    document_number: str
    counterparty: str | None
    counterparty_tax_id: str | None
    currency: str
    open_amount_cents: int
    issue_date: date | None = None
    due_date: date | None = None
    reference: str | None = None

    @property
    def expected_sign(self) -> int:
        return 1 if self.kind == ItemKind.RECEIVABLE else -1

    def reference_tokens(self) -> set[str]:
        """Formas en que el número del documento aparece en un extracto.

        "F001-00000123" → F00100000123 y F001123; también la referencia propia de
        la partida (número de pedido, contrato…).
        """
        tokens: set[str] = set()
        for value in (self.document_number, self.reference):
            full = compact(value)
            if len(full) >= 4:
                tokens.add(full)
            m = re.match(r"^\s*([A-Z0-9]{4})\s*[-\s]\s*0*(\d+)\s*$", (value or "").upper())
            if m:
                tokens.add(f"{m[1]}{m[2]}")
        return tokens
