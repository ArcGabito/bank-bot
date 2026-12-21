"""Repositorio de extractos, movimientos, partidas abiertas y conciliaciones (SQLAlchemy 2.0 ORM).

Las consultas se construyen con los modelos de ``models.py`` y se ejecutan sobre la
conexión de la transacción en curso: ``transaction()`` devuelve un repositorio ligado a
ella para que varios cambios se apliquen juntos o ninguno.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Any

from sqlalchemy import Connection, Executable, case, exists, func, insert, literal, select, update

from bankbot.domain.matching import MATCHING_RULES_VERSION, Proposal
from bankbot.domain.models import BankTransaction, ItemStatus, OpenItem, Statement
from bankbot.infrastructure.db import models as m
from bankbot.infrastructure.db.connection import Database
from bankbot.infrastructure.db.rows import Row, as_row

_NOW = func.sysutcdatetime()
_OPEN = (ItemStatus.OPEN, ItemStatus.PARTIAL)


def month_range(month: str) -> tuple[date, date]:
    year, mon = (int(p) for p in month.split("-"))
    return date(year, mon, 1), (date(year + 1, 1, 1) if mon == 12 else date(year, mon + 1, 1))


def _clip(value: object, size: int) -> str | None:
    return None if value is None else str(value)[:size]


class Repository:
    def __init__(self, db: Database, conn: Connection | None = None):
        self.db = db
        self.conn = conn

    @contextmanager
    def _c(self) -> Iterator[Connection]:
        if self.conn is not None:
            yield self.conn
        else:
            with self.db.begin() as conn:
                yield conn

    @contextmanager
    def transaction(self) -> Iterator[Repository]:
        if self.conn is not None:
            yield self
            return
        with self.db.begin() as conn:
            yield Repository(self.db, conn)

    def _all(self, statement: Executable) -> list[Row]:
        with self._c() as conn:
            return [as_row(r) for r in conn.execute(statement).mappings()]

    def _one(self, statement: Executable) -> Row | None:
        with self._c() as conn:
            row = conn.execute(statement).mappings().first()
            return as_row(row) if row is not None else None

    def _exec(self, statement: Executable, params: list[dict[str, Any]] | None = None) -> int:
        with self._c() as conn:
            result = conn.execute(statement, params) if params else conn.execute(statement)
            return int(getattr(result, "rowcount", 0) or 0)

    # --- Extractos y movimientos -------------------------------------------------

    def find_statement(self, sha256: str, account: str) -> Row | None:
        return self._one(
            select(m.Statement).where(m.Statement.sha256 == sha256, m.Statement.account == account)
        )

    def save_statement(
        self, statement: Statement, *, sha256: str, file_name: str, user: str | None
    ) -> tuple[int, int]:
        """Guarda el extracto y sus movimientos nuevos. Devuelve (id, movimientos nuevos)."""
        with self.transaction() as tx, tx._c() as conn:
            statement_id = int(
                conn.execute(
                    insert(m.Statement)
                    .values(
                        sha256=sha256,
                        file_name=file_name[:260],
                        format=statement.format,
                        account=statement.account,
                        currency=statement.currency,
                        period_start=statement.period_start,
                        period_end=statement.period_end,
                        opening_balance_cents=statement.opening_balance_cents,
                        closing_balance_cents=statement.closing_balance_cents,
                        transactions=len(statement.transactions),
                        imported_by=user,
                    )
                    .returning(m.Statement.id)
                ).scalar_one()
            )
            new = 0
            columns = (
                "statement_id",
                "account",
                "booking_date",
                "value_date",
                "amount_cents",
                "currency",
                "description",
                "reference",
                "operation_number",
                "balance_cents",
                "fingerprint",
            )
            for t in statement.transactions:
                fingerprint = t.fingerprint()
                values = (
                    statement_id,
                    t.account,
                    t.booking_date,
                    t.value_date,
                    t.amount_cents,
                    t.currency,
                    t.description[:1000],
                    _clip(t.reference, 200),
                    _clip(t.operation_number, 100),
                    t.balance_cents,
                    fingerprint,
                )
                # INSERT … SELECT … WHERE NOT EXISTS: una sola sentencia, sin carrera con otra
                # importación del mismo extracto (o de uno que se superpone).
                source = select(
                    *(
                        literal(v, m.BankTransaction.__table__.c[c].type)
                        for c, v in zip(columns, values, strict=True)
                    )
                ).where(~exists().where(m.BankTransaction.fingerprint == fingerprint))
                new += int(
                    conn.execute(
                        insert(m.BankTransaction).from_select(list(columns), source)
                    ).rowcount
                    or 0
                )
            conn.execute(
                update(m.Statement)
                .where(m.Statement.id == statement_id)
                .values(new_transactions=new)
            )
        return statement_id, new

    def list_statements(self, account: str | None = None) -> list[Row]:
        query = select(m.Statement).order_by(
            m.Statement.account, m.Statement.period_start, m.Statement.id
        )
        if account:
            query = query.where(m.Statement.account == account)
        return self._all(query)

    def transactions_for_matching(self) -> list[tuple[int, BankTransaction]]:
        return [
            (
                r["id"],
                BankTransaction(
                    account=r["account"],
                    booking_date=r["booking_date"],
                    value_date=r["value_date"],
                    amount_cents=int(r["amount_cents"]),
                    currency=r["currency"],
                    description=r["description"],
                    reference=r["reference"],
                    operation_number=r["operation_number"],
                ),
            )
            for r in self._all(
                select(m.BankTransaction)
                .where(m.BankTransaction.status == "unmatched")
                .order_by(m.BankTransaction.booking_date, m.BankTransaction.id)
            )
        ]

    def get_transaction(self, transaction_id: int) -> Row | None:
        return self._one(select(m.BankTransaction).where(m.BankTransaction.id == transaction_id))

    def search_transactions(
        self,
        *,
        status: str | None = None,
        account: str | None = None,
        month: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        conditions: list[Any] = []
        if status:
            conditions.append(m.BankTransaction.status == status)
        if account:
            conditions.append(m.BankTransaction.account == account)
        if month:
            start, end = month_range(month)
            conditions += [
                m.BankTransaction.booking_date >= start,
                m.BankTransaction.booking_date < end,
            ]
        with self._c() as conn:
            total = conn.execute(
                select(func.count()).select_from(m.BankTransaction).where(*conditions)
            ).scalar_one()
            items = [
                as_row(r)
                for r in conn.execute(
                    select(m.BankTransaction)
                    .where(*conditions)
                    .order_by(m.BankTransaction.booking_date.desc(), m.BankTransaction.id.desc())
                    .offset(int(offset))
                    .limit(int(limit))
                ).mappings()
            ]
        return items, int(total or 0)

    def set_transaction_status(
        self,
        transaction_id: int,
        status: str,
        *,
        category: str | None = None,
        note: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status, "category": category, "updated_at": _NOW}
        if note is not None:
            values["note"] = _clip(note, 1000)
        self._exec(
            update(m.BankTransaction).where(m.BankTransaction.id == transaction_id).values(**values)
        )

    # --- Partidas abiertas -------------------------------------------------------

    def upsert_open_item(self, item: dict[str, Any]) -> str:
        """Alta o actualización por (source, external_id). Devuelve inserted | updated | unchanged."""
        key = (m.OpenItem.source == item["source"], m.OpenItem.external_id == item["external_id"])
        existing = self._one(select(m.OpenItem).where(*key))
        values = {
            "kind": item["kind"],
            "document_number": item["document_number"][:60],
            "counterparty": _clip(item.get("counterparty"), 300),
            "counterparty_tax_id": _clip(item.get("counterparty_tax_id"), 20),
            "issue_date": item.get("issue_date"),
            "due_date": item.get("due_date"),
            "currency": item["currency"],
            "amount_cents": item["amount_cents"],
            "reference": _clip(item.get("reference"), 200),
        }
        if existing is None:
            self._exec(
                insert(m.OpenItem).values(
                    source=item["source"],
                    external_id=item["external_id"][:100],
                    open_amount_cents=item["amount_cents"],
                    **values,
                )
            )
            return "inserted"
        paid = int(existing["amount_cents"]) - int(existing["open_amount_cents"])
        if int(existing["amount_cents"]) == item["amount_cents"] and existing[
            "due_date"
        ] == item.get("due_date"):
            return "unchanged"
        open_amount = max(item["amount_cents"] - paid, 0)
        status = (
            ItemStatus.PAID
            if open_amount == 0
            else (ItemStatus.PARTIAL if paid else ItemStatus.OPEN)
        )
        self._exec(
            update(m.OpenItem)
            .where(*key)
            .values(open_amount_cents=open_amount, status=status, updated_at=_NOW, **values)
        )
        return "updated"

    def open_items(self) -> list[OpenItem]:
        return [
            OpenItem(
                id=r["id"],
                kind=r["kind"],
                document_number=r["document_number"],
                counterparty=r["counterparty"],
                counterparty_tax_id=r["counterparty_tax_id"],
                currency=r["currency"],
                open_amount_cents=int(r["open_amount_cents"]),
                issue_date=r["issue_date"],
                due_date=r["due_date"],
                reference=r["reference"],
            )
            for r in self._all(
                select(m.OpenItem)
                .where(m.OpenItem.status.in_(_OPEN))
                .order_by(m.OpenItem.due_date, m.OpenItem.id)
            )
        ]

    def list_open_items(
        self, *, status: str | None = None, kind: str | None = None, limit: int = 500
    ) -> list[Row]:
        query = select(m.OpenItem).order_by(m.OpenItem.due_date, m.OpenItem.id).limit(int(limit))
        if status:
            query = query.where(m.OpenItem.status == status)
        if kind:
            query = query.where(m.OpenItem.kind == kind)
        return self._all(query)

    def get_open_items(self, ids: Sequence[int]) -> list[Row]:
        if not ids:
            return []
        return self._all(select(m.OpenItem).where(m.OpenItem.id.in_(list(ids))))

    def apply_payment(self, item_id: int, amount_cents: int) -> None:
        """Descuenta (o, con importe negativo, repone) lo pagado y recalcula el estado."""
        remaining = m.OpenItem.open_amount_cents - amount_cents
        self._exec(
            update(m.OpenItem)
            .where(m.OpenItem.id == item_id)
            .values(
                open_amount_cents=remaining,
                status=case(
                    (remaining <= 0, ItemStatus.PAID),
                    (remaining < m.OpenItem.amount_cents, ItemStatus.PARTIAL),
                    else_=ItemStatus.OPEN,
                ),
                updated_at=_NOW,
            )
        )

    # --- Conciliaciones ----------------------------------------------------------

    def insert_match(self, proposal: Proposal, *, status: str, user: str | None = None) -> int:
        with self._c() as conn:
            match_id = int(
                conn.execute(
                    insert(m.Match)
                    .values(
                        transaction_id=proposal.transaction_id,
                        match_rule=proposal.rule[:40],
                        rules_version=MATCHING_RULES_VERSION,
                        confidence=round(proposal.confidence, 3),
                        explanation=proposal.explanation[:1000],
                        category=proposal.category,
                        status=status,
                        decided_by=user,
                        decided_at=None if status == "proposed" else _NOW,
                    )
                    .returning(m.Match.id)
                ).scalar_one()
            )
            if proposal.items:
                conn.execute(
                    insert(m.MatchItem),
                    [
                        {"match_id": match_id, "open_item_id": i, "amount_cents": a}
                        for i, a in proposal.items
                    ],
                )
        return match_id

    def _match_items(self, match_ids: Sequence[int]) -> list[Row]:
        return self._all(
            select(
                m.MatchItem.match_id,
                m.MatchItem.open_item_id,
                m.MatchItem.amount_cents,
                m.OpenItem.document_number,
                m.OpenItem.counterparty,
                m.OpenItem.kind,
            )
            .join(m.OpenItem, m.OpenItem.id == m.MatchItem.open_item_id)
            .where(m.MatchItem.match_id.in_(list(match_ids)))
        )

    def get_match(self, match_id: int) -> Row | None:
        match = self._one(
            select(m.Match, m.Match.match_rule.label("rule")).where(m.Match.id == match_id)
        )
        if match:
            match["items"] = [
                {k: v for k, v in i.items() if k != "match_id"}
                for i in self._match_items([match_id])
            ]
        return match

    def list_matches(self, status: str = "proposed", limit: int = 200) -> list[Row]:
        matches = self._all(
            select(
                m.Match,
                m.Match.match_rule.label("rule"),
                m.BankTransaction.booking_date,
                m.BankTransaction.amount_cents,
                m.BankTransaction.currency,
                m.BankTransaction.description,
                m.BankTransaction.account,
            )
            .join(m.BankTransaction, m.BankTransaction.id == m.Match.transaction_id)
            .where(m.Match.status == status)
            .order_by(m.Match.confidence.desc(), m.Match.id)
            .limit(int(limit))
        )
        if matches:
            items = self._match_items([x["id"] for x in matches])
            for match in matches:
                match["items"] = [i for i in items if i["match_id"] == match["id"]]
        return matches

    def set_match_status(
        self, match_id: int, status: str, *, user: str, note: str | None = None
    ) -> None:
        values: dict[str, Any] = {"status": status, "decided_by": user[:100], "decided_at": _NOW}
        if note is not None:
            values["note"] = _clip(note, 1000)
        self._exec(update(m.Match).where(m.Match.id == match_id).values(**values))

    def rejected_sets(self) -> dict[int, set[frozenset[int]]]:
        """Combinaciones (movimiento → partidas) que una persona ya rechazó: no se vuelven a proponer."""
        result: dict[int, set[frozenset[int]]] = {}
        grouped: dict[int, tuple[int, set[int]]] = {}
        for r in self._all(
            select(m.Match.id, m.Match.transaction_id, m.MatchItem.open_item_id)
            .join(m.MatchItem, m.MatchItem.match_id == m.Match.id)
            .where(m.Match.status == "rejected")
        ):
            grouped.setdefault(r["id"], (r["transaction_id"], set()))[1].add(r["open_item_id"])
        for tx_id, items in grouped.values():
            result.setdefault(tx_id, set()).add(frozenset(items))
        return result

    def audit(
        self, entity: str, entity_id: int, action: str, user: str, detail: str | None = None
    ) -> None:
        self._exec(
            insert(m.AuditLog).values(
                entity=entity,
                entity_id=entity_id,
                action=action,
                detail=_clip(detail, 1000),
                user=user[:100],
            )
        )

    def list_audit(self, entity: str, entity_id: int) -> list[Row]:
        return self._all(
            select(m.AuditLog)
            .where(m.AuditLog.entity == entity, m.AuditLog.entity_id == entity_id)
            .order_by(m.AuditLog.id)
        )

    # --- Informes ----------------------------------------------------------------

    def status_summary(self) -> dict[str, Any]:
        def count_by(column: Any) -> dict[str, int]:
            rows = self._all(select(column.label("k"), func.count().label("n")).group_by(column))
            return {r["k"]: int(r["n"]) for r in rows}

        with self._c() as conn:
            statements = conn.execute(select(func.count()).select_from(m.Statement)).scalar_one()
        return {
            "transactions": count_by(m.BankTransaction.status),
            "open_items": count_by(m.OpenItem.status),
            "matches": count_by(m.Match.status),
            "statements": int(statements or 0),
        }

    def report_rows(self, *, month: str, account: str | None = None) -> dict[str, list[Row]]:
        start, end = month_range(month)
        t = m.BankTransaction
        in_month = [t.booking_date >= start, t.booking_date < end]
        if account:
            in_month.append(t.account == account)
        matched = self._all(
            select(
                t.id,
                t.account,
                t.booking_date,
                t.amount_cents,
                t.currency,
                t.description,
                t.operation_number,
                m.Match.match_rule.label("rule"),
                m.Match.confidence,
                m.Match.decided_by,
                m.MatchItem.amount_cents.label("item_amount_cents"),
                m.OpenItem.document_number,
                m.OpenItem.counterparty,
                m.OpenItem.kind,
            )
            .join(m.Match, (m.Match.transaction_id == t.id) & (m.Match.status == "confirmed"))
            .outerjoin(m.MatchItem, m.MatchItem.match_id == m.Match.id)
            .outerjoin(m.OpenItem, m.OpenItem.id == m.MatchItem.open_item_id)
            .where(*in_month)
            .order_by(t.booking_date, t.id)
        )
        pending = self._all(
            select(t)
            .where(t.status.in_(("unmatched", "proposed")), *in_month)
            .order_by(t.booking_date, t.id)
        )
        open_items = self._all(
            select(m.OpenItem)
            .where(m.OpenItem.status.in_(_OPEN))
            .order_by(m.OpenItem.kind, m.OpenItem.due_date, m.OpenItem.id)
        )
        return {"matched": matched, "pending": pending, "open_items": open_items}

    # --- Ejecuciones -------------------------------------------------------------

    def start_bot_run(self, *, trigger: str, host: str | None, pid: int | None) -> int:
        row = self._one(
            insert(m.BotRun)
            .values(trigger=trigger, status="running", host=host, pid=pid)
            .returning(m.BotRun.id)
        )
        assert row is not None
        return int(row["id"])

    def finish_bot_run(
        self, run_id: int, *, status: str, exit_code: int, summary: Any, error: str | None
    ) -> None:
        self._exec(
            update(m.BotRun)
            .where(m.BotRun.id == run_id)
            .values(
                status=status,
                exit_code=exit_code,
                summary=json.dumps(summary, ensure_ascii=False, default=str),
                error_message=_clip(error, 4000),
                finished_at=_NOW,
            )
        )

    def close_abandoned_bot_runs(self) -> int:
        return self._exec(
            update(m.BotRun)
            .where(m.BotRun.status == "running")
            .values(
                status="failed",
                error_message="La ejecución terminó de forma inesperada",
                finished_at=_NOW,
            )
        )

    def list_bot_runs(self, limit: int = 10) -> list[Row]:
        result = self._all(select(m.BotRun).order_by(m.BotRun.id.desc()).limit(int(limit)))
        for r in result:
            r["summary"] = json.loads(r["summary"]) if r.get("summary") else None
        return result
