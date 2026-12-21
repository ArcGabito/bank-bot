"""Motor de conciliación: propone qué partida abierta paga cada movimiento.

Determinista y explicable: cada propuesta dice qué regla la produjo y con qué
confianza. Las de confianza alta se confirman solas; el resto queda para que
una persona las acepte o rechace en la bandeja.

Reglas, de más a menos fiable:
1. El número del documento (o la referencia) aparece en el movimiento y el importe coincide.
2. El RUC de la contraparte aparece en el movimiento y el importe coincide.
3. El nombre de la contraparte aparece en el movimiento y el importe coincide.
4. Un pago agrupado: la suma de varias partidas de la misma contraparte.
5. Mismo importe y fecha cercana al vencimiento, con un solo candidato.
6. Gastos bancarios sin partida: ITF, comisiones, mantenimiento, portes, intereses.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date

from bankbot.domain.models import BankTransaction, OpenItem, normalize_text

MATCHING_RULES_VERSION = "2026.11.1"

#: Palabras que no identifican a una empresa.
_STOPWORDS = frozenset(
    [
        "S",
        "A",
        "C",
        "SAC",
        "SA",
        "SAA",
        "SRL",
        "EIRL",
        "E",
        "I",
        "R",
        "L",
        "CIA",
        "COMPANIA",
        "DE",
        "DEL",
        "LA",
        "EL",
        "LOS",
        "LAS",
        "Y",
        "THE",
        "INC",
        "LTD",
        "LLC",
        "CORP",
        "PERU",
        "PERUANA",
        "SOCIEDAD",
        "ANONIMA",
        "CERRADA",
        "EMPRESA",
        "GRUPO",
        "SERVICIOS",
        "COMERCIAL",
    ]
)

#: (categoría, patrón, confianza) para movimientos sin partida abierta.
BANK_CHARGE_RULES: tuple[tuple[str, re.Pattern[str], float], ...] = (
    ("itf", re.compile(r"\bITF\b|IMPUESTO A LAS TRANSACCIONES"), 0.98),
    (
        "comision_bancaria",
        re.compile(
            r"\bCOMISION|\bCOMIS\b|\bCOM\b|\bPORTES?\b|\bMANTENIMIENTO\b|\bMANT CTA\b|CARGO POR SERVICIO"
        ),
        0.96,
    ),
    ("intereses", re.compile(r"\bINTERES(ES)?\b"), 0.9),
    ("impuestos", re.compile(r"\bSUNAT\b|\bPAGO DE TRIBUTOS\b|\bNPS\b"), 0.8),
)


@dataclass
class Proposal:
    transaction_id: int
    rule: str
    confidence: float
    explanation: str
    items: list[tuple[int, int]] = field(default_factory=list)
    category: str | None = None

    @property
    def item_ids(self) -> set[int]:
        return {item_id for item_id, _ in self.items}


def transaction_tokens(tx: BankTransaction) -> set[str]:
    """Palabras del movimiento y sus pares unidos ("F001 123" → F001123; "F001 000123" → F001123)."""
    words = tx.text.split()
    tokens = set(words)
    for a, b in itertools.pairwise(words):
        tokens.add(a + b)
        if b.isdigit():
            tokens.add(a + b.lstrip("0"))
    for word in words:
        # "F00100000123" → también F001123.
        m = re.fullmatch(r"([A-Z0-9]{4})0*(\d+)", word)
        if m and not word.isdigit():
            tokens.add(m[1] + m[2])
    return tokens


def _name_words(name: str | None) -> list[str]:
    return [w for w in normalize_text(name).split() if len(w) >= 3 and w not in _STOPWORDS]


def name_matches(name: str | None, tokens: set[str]) -> bool:
    words = _name_words(name)
    if not words:
        return False
    if len(words) == 1:
        return len(words[0]) >= 5 and words[0] in tokens
    return sum(w in tokens for w in words) >= 2


def _reference_date(item: OpenItem) -> date | None:
    return item.due_date or item.issue_date


def _within(tx: BankTransaction, item: OpenItem, window_days: int) -> bool:
    ref = _reference_date(item)
    return ref is None or abs((tx.booking_date - ref).days) <= window_days


def _best_for(
    tx_id: int,
    tx: BankTransaction,
    candidates: Sequence[OpenItem],
    *,
    tolerance: int,
    window_days: int,
    max_group: int,
    rejected: set[frozenset[int]],
) -> Proposal | None:
    amount = abs(tx.amount_cents)
    tokens = transaction_tokens(tx)
    usable = [
        c
        for c in candidates
        if c.currency == tx.currency
        and c.expected_sign * tx.amount_cents > 0
        and c.open_amount_cents > 0
    ]

    def ok(items: Iterable[OpenItem]) -> bool:
        return frozenset(i.id for i in items) not in rejected

    def equal(item: OpenItem) -> bool:
        return abs(item.open_amount_cents - amount) <= tolerance

    # 1. Número del documento o referencia en el texto del movimiento.
    by_reference = [c for c in usable if c.reference_tokens() & tokens and ok([c])]
    exact = [c for c in by_reference if equal(c)]
    if len(exact) == 1:
        item = exact[0]
        return Proposal(
            tx_id,
            "referencia",
            0.99,
            f"El movimiento menciona {item.document_number} y el importe coincide",
            [(item.id, amount)],
        )
    if len(by_reference) == 1:
        item = by_reference[0]
        if amount < item.open_amount_cents:
            return Proposal(
                tx_id,
                "referencia_parcial",
                0.9,
                f"El movimiento menciona {item.document_number}: pago parcial de {amount / 100:.2f} "
                f"de {item.open_amount_cents / 100:.2f}",
                [(item.id, amount)],
            )
        return Proposal(
            tx_id,
            "referencia_exceso",
            0.7,
            f"El movimiento menciona {item.document_number} pero paga más de lo pendiente "
            f"({amount / 100:.2f} frente a {item.open_amount_cents / 100:.2f})",
            [(item.id, item.open_amount_cents)],
        )

    # 2-3. Contraparte identificada por RUC o por nombre.
    by_tax_id = [c for c in usable if c.counterparty_tax_id and c.counterparty_tax_id in tokens]
    by_name = [c for c in usable if c not in by_tax_id and name_matches(c.counterparty, tokens)]
    for group, rule, confidence, label in (
        (by_tax_id, "ruc", 0.96, "el RUC"),
        (by_name, "nombre", 0.9, "el nombre"),
    ):
        same_amount = [c for c in group if equal(c) and ok([c])]
        if same_amount:
            # Varias del mismo importe: la de fecha más cercana.
            item = min(
                same_amount,
                key=lambda c: abs((tx.booking_date - (_reference_date(c) or tx.booking_date)).days),
            )
            penalty = 0.0 if len(same_amount) == 1 else 0.1
            return Proposal(
                tx_id,
                rule,
                confidence - penalty,
                f"El movimiento menciona {label} de {item.counterparty or item.counterparty_tax_id} y el importe coincide con {item.document_number}",
                [(item.id, amount)],
            )
        # 4. Pago agrupado de la misma contraparte.
        pool = sorted(group, key=lambda c: (_reference_date(c) or date.min, c.id))[:15]
        for size in range(2, min(max_group, len(pool)) + 1):
            for combo in itertools.combinations(pool, size):
                if abs(sum(c.open_amount_cents for c in combo) - amount) <= tolerance and ok(combo):
                    docs = ", ".join(c.document_number for c in combo)
                    return Proposal(
                        tx_id,
                        f"{rule}_agrupado",
                        confidence - 0.06,
                        f"Pago agrupado de {combo[0].counterparty or combo[0].counterparty_tax_id}: {docs}",
                        [(c.id, c.open_amount_cents) for c in combo],
                    )

    # 5. Mismo importe y fecha cercana.
    nearby = [c for c in usable if equal(c) and _within(tx, c, window_days) and ok([c])]
    if len(nearby) == 1:
        item = nearby[0]
        return Proposal(
            tx_id,
            "importe_fecha",
            0.8,
            f"Mismo importe que {item.document_number} ({item.counterparty or 'sin contraparte'}) en una fecha cercana",
            [(item.id, amount)],
        )
    if len(nearby) > 1:
        item = min(
            nearby,
            key=lambda c: abs((tx.booking_date - (_reference_date(c) or tx.booking_date)).days),
        )
        return Proposal(
            tx_id,
            "importe_fecha_ambiguo",
            0.55,
            f"{len(nearby)} partidas con el mismo importe; la más cercana en fecha es {item.document_number}",
            [(item.id, amount)],
        )

    # 6. Gastos bancarios sin partida abierta.
    text = tx.text
    for category, pattern, confidence in BANK_CHARGE_RULES:
        if pattern.search(text):
            return Proposal(
                tx_id,
                f"gasto_{category}",
                confidence,
                f"Movimiento bancario: {category.replace('_', ' ')}",
                category=category,
            )
    return None


def propose_matches(
    transactions: Sequence[tuple[int, BankTransaction]],
    open_items: Sequence[OpenItem],
    *,
    tolerance_cents: int = 0,
    date_window_days: int = 45,
    max_group_size: int = 5,
    rejected: dict[int, set[frozenset[int]]] | None = None,
) -> list[Proposal]:
    """Una propuesta como máximo por movimiento; una partida no se propone dos veces.

    Se asignan primero las propuestas más seguras (orden por confianza), de modo
    que un pago con referencia no pierda su partida ante uno que solo coincide en importe.
    """
    rejected = rejected or {}
    candidates = [
        p
        for tx_id, tx in transactions
        if (
            p := _best_for(
                tx_id,
                tx,
                open_items,
                tolerance=tolerance_cents,
                window_days=date_window_days,
                max_group=max_group_size,
                rejected=rejected.get(tx_id, set()),
            )
        )
    ]
    taken: set[int] = set()
    remaining_by_item = {i.id: i.open_amount_cents for i in open_items}
    result: list[Proposal] = []
    for proposal in sorted(candidates, key=lambda p: -p.confidence):
        if proposal.item_ids & taken:
            continue
        if any(remaining_by_item.get(i, 0) < amt for i, amt in proposal.items):
            continue
        for item_id, amount in proposal.items:
            remaining_by_item[item_id] -= amount
            if remaining_by_item[item_id] <= 0:
                taken.add(item_id)
        if proposal.rule == "referencia_parcial":
            taken |= (
                proposal.item_ids
            )  # Un pago parcial por ciclo; el siguiente se revisa con el saldo nuevo.
        result.append(proposal)
    return sorted(result, key=lambda p: p.transaction_id)
