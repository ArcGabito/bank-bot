"""Modelos ORM (SQLAlchemy 2.0) de todas las tablas de BankBot.

Generados con ``sqlacodegen`` desde una base con todas las migraciones aplicadas y
ajustados a mano: clases en singular y solo las relaciones que usa el código. El
esquema lo siguen creando las migraciones T-SQL (``migrations.py``); al agregar una,
actualiza aquí el modelo. ``tests/integration/test_models.py`` comprueba que cada
columna mapeada exista en la base.
"""

from __future__ import annotations

import datetime
import decimal
import json
from typing import Any

from sqlalchemy import (
    BINARY,
    DECIMAL,
    BigInteger,
    Boolean,
    Column,
    Date,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Table,
    Unicode,
    UnicodeText,
    text,
)
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime.datetime:
    """DATETIME2 guarda UTC sin zona."""
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_api_keys"),
        Index("uq_api_keys_hash", "key_hash", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    prefix: Mapped[str] = mapped_column(Unicode(16), nullable=False)
    key_hash: Mapped[bytes] = mapped_column(BINARY(32), nullable=False)
    scope: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("((1))"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    created_by: Mapped[str | None] = mapped_column(Unicode(100))
    last_used_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_audit_log"),
        Index("ix_audit_log_entity", "entity", "entity_id", mssql_clustered=False),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    entity: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(Unicode(30), nullable=False)
    user: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    detail: Mapped[str | None] = mapped_column(Unicode(1000))


class BotRun(Base):
    __tablename__ = "bot_runs"
    __table_args__ = (PrimaryKeyConstraint("id", name="pk_bot_runs"),)

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    trigger: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    status: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    exit_code: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(UnicodeText())
    error_message: Mapped[str | None] = mapped_column(Unicode(4000))
    host: Mapped[str | None] = mapped_column(Unicode(255))
    pid: Mapped[int | None] = mapped_column(Integer)
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_jobs"),
        Index(
            "ix_jobs_parent",
            "parent_id",
            mssql_clustered=False,
            mssql_where="([parent_id] IS NOT NULL)",
        ),
        Index(
            "ix_jobs_status",
            "status",
            "published_at",
            mssql_clustered=False,
            mssql_include=["run_after", "created_at"],
        ),
        Index("ix_jobs_task", "task", "id", mssql_clustered=False),
        Index(
            "uq_jobs_dedupe",
            "dedupe_key",
            mssql_clustered=False,
            mssql_where="([dedupe_key] IS NOT NULL)",
            unique=True,
        ),
        Index(
            "uq_jobs_idempotency",
            "idempotency_key",
            mssql_clustered=False,
            mssql_where="([idempotency_key] IS NOT NULL)",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    task: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    queue: Mapped[str] = mapped_column(Unicode(40), nullable=False)
    status: Mapped[str] = mapped_column(Unicode(12), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("((0))"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    payload: Mapped[str | None] = mapped_column(UnicodeText())
    result: Mapped[str | None] = mapped_column(UnicodeText())
    error_message: Mapped[str | None] = mapped_column(Unicode(4000))
    dedupe_key: Mapped[str | None] = mapped_column(Unicode(200))
    idempotency_key: Mapped[str | None] = mapped_column(Unicode(200))
    parent_id: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[str | None] = mapped_column(Unicode(150))
    worker: Mapped[str | None] = mapped_column(Unicode(200))
    run_after: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    published_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    started_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)


class OpenItem(Base):
    __tablename__ = "open_items"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_open_items"),
        Index("ix_open_items_status", "status", "currency", "kind", mssql_clustered=False),
        Index("uq_open_items", "source", "external_id", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    source: Mapped[str] = mapped_column(Unicode(30), nullable=False)
    external_id: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    kind: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    document_number: Mapped[str] = mapped_column(Unicode(60), nullable=False)
    currency: Mapped[str] = mapped_column(Unicode(3), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    open_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        Unicode(10), nullable=False, server_default=text("(N'open')")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    counterparty: Mapped[str | None] = mapped_column(Unicode(300))
    counterparty_tax_id: Mapped[str | None] = mapped_column(Unicode(20))
    issue_date: Mapped[datetime.date | None] = mapped_column(Date)
    due_date: Mapped[datetime.date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(Unicode(200))


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_outbox_events"),
        Index("ix_outbox_events_type", "type", "id", mssql_clustered=False),
        Index("uq_outbox_events_event", "event_id", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    event_id: Mapped[str] = mapped_column(Unicode(36), nullable=False)
    type: Mapped[str] = mapped_column(Unicode(80), nullable=False)
    data: Mapped[str] = mapped_column(UnicodeText(), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    subject: Mapped[str | None] = mapped_column(Unicode(100))
    company_id: Mapped[int | None] = mapped_column(Integer)

    deliveries: Mapped[list[WebhookDelivery]] = relationship(back_populates="event")

    def envelope(self, source: str) -> dict[str, Any]:
        """El evento en formato CloudEvents 1.0."""
        stamp = (
            self.created_at.isoformat(timespec="milliseconds") + "Z" if self.created_at else None
        )
        return {
            "specversion": "1.0",
            "id": self.event_id,
            "type": self.type,
            "source": source,
            "subject": self.subject,
            "time": stamp,
            "datacontenttype": "application/json",
            "data": json.loads(self.data),
        }


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (PrimaryKeyConstraint("name", name="pk_schedules"),)

    name: Mapped[str] = mapped_column(Unicode(60), primary_key=True)
    task: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    cron: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("((1))"))
    source: Mapped[str] = mapped_column(
        Unicode(10), nullable=False, server_default=text("(N'config')")
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    payload: Mapped[str | None] = mapped_column(UnicodeText())
    next_run_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    last_run_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    last_job_id: Mapped[int | None] = mapped_column(BigInteger)


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"
    __table_args__ = (PrimaryKeyConstraint("version", name="pk_schema_migrations"),)

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    applied_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )


class Statement(Base):
    __tablename__ = "statements"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_statements"),
        Index("uq_statements", "sha256", "account", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    sha256: Mapped[str] = mapped_column(Unicode(64), nullable=False)
    file_name: Mapped[str] = mapped_column(Unicode(260), nullable=False)
    format: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    account: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    currency: Mapped[str] = mapped_column(Unicode(3), nullable=False)
    transactions: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("((0))"))
    new_transactions: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("((0))")
    )
    imported_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    period_start: Mapped[datetime.date | None] = mapped_column(Date)
    period_end: Mapped[datetime.date | None] = mapped_column(Date)
    opening_balance_cents: Mapped[int | None] = mapped_column(BigInteger)
    closing_balance_cents: Mapped[int | None] = mapped_column(BigInteger)
    imported_by: Mapped[str | None] = mapped_column(Unicode(100))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_users"),
        Index("uq_users_username", "username", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    username: Mapped[str] = mapped_column(Unicode(40), nullable=False)
    display_name: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    password_hash: Mapped[str] = mapped_column(Unicode(200), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("((1))"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    last_login_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)


t_v_bank_transactions = Table(
    "v_bank_transactions",
    Base.metadata,
    Column("id", Integer, nullable=False),
    Column("account", Unicode(50), nullable=False),
    Column("booking_date", Date, nullable=False),
    Column("value_date", Date),
    Column("currency", Unicode(3), nullable=False),
    Column("amount", DECIMAL(18, 2)),
    Column("description", Unicode(1000), nullable=False),
    Column("reference", Unicode(200)),
    Column("operation_number", Unicode(100)),
    Column("status", Unicode(12), nullable=False),
    Column("category", Unicode(40)),
    Column("balance", DECIMAL(18, 2)),
    Column("statement_file", Unicode(260), nullable=False),
)


class Webhook(Base):
    __tablename__ = "webhooks"
    __table_args__ = (PrimaryKeyConstraint("id", name="pk_webhooks"),)

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    url: Mapped[str] = mapped_column(Unicode(500), nullable=False)
    secret: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    events: Mapped[str] = mapped_column(Unicode(500), nullable=False, server_default=text("(N'*')"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("((1))"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    company_id: Mapped[int | None] = mapped_column(Integer)

    def wants(self, event_type: str, company_id: int | None) -> bool:
        """¿Está suscrito a este evento? Patrones: "*", el tipo exacto o "statement.*"."""
        if not self.active:
            return False
        if self.company_id is not None and company_id != self.company_id:
            return False
        for pattern in (p.strip() for p in self.events.split(",")):
            if pattern in ("*", event_type):
                return True
            if pattern.endswith(".*") and event_type.startswith(pattern[:-1]):
                return True
        return False


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["statement_id"], ["statements.id"], name="fk_bank_transactions_statement"
        ),
        PrimaryKeyConstraint("id", name="pk_bank_transactions"),
        Index("ix_bank_transactions_date", "account", "booking_date", mssql_clustered=False),
        Index(
            "ix_bank_transactions_status",
            "status",
            "account",
            "booking_date",
            mssql_clustered=False,
        ),
        Index("uq_bank_transactions_fp", "fingerprint", mssql_clustered=False, unique=True),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    statement_id: Mapped[int] = mapped_column(Integer, nullable=False)
    account: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    booking_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Unicode(3), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(1000), nullable=False)
    fingerprint: Mapped[str] = mapped_column(Unicode(64), nullable=False)
    status: Mapped[str] = mapped_column(
        Unicode(12), nullable=False, server_default=text("(N'unmatched')")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    value_date: Mapped[datetime.date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(Unicode(200))
    operation_number: Mapped[str | None] = mapped_column(Unicode(100))
    balance_cents: Mapped[int | None] = mapped_column(BigInteger)
    category: Mapped[str | None] = mapped_column(Unicode(40))
    note: Mapped[str | None] = mapped_column(Unicode(1000))


class ReviewSession(Base):
    __tablename__ = "review_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_review_sessions_user"
        ),
        PrimaryKeyConstraint("token_hash", name="pk_review_sessions"),
    )

    token_hash: Mapped[bytes] = mapped_column(BINARY(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_version: Mapped[datetime.datetime] = mapped_column(DATETIME2, nullable=False)
    csrf_token: Mapped[str] = mapped_column(Unicode(64), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    expires_at: Mapped[datetime.datetime] = mapped_column(DATETIME2, nullable=False)
    ip: Mapped[str | None] = mapped_column(Unicode(64))


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["event_id"], ["outbox_events.id"], ondelete="CASCADE", name="fk_deliveries_event"
        ),
        ForeignKeyConstraint(
            ["webhook_id"], ["webhooks.id"], ondelete="CASCADE", name="fk_deliveries_webhook"
        ),
        PrimaryKeyConstraint("id", name="pk_webhook_deliveries"),
        Index(
            "ix_webhook_deliveries_pending",
            "status",
            "id",
            mssql_clustered=False,
            mssql_where="([status]=N'pending')",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    webhook_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        Unicode(12), nullable=False, server_default=text("(N'pending')")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("((0))"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Unicode(1000))
    delivered_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)

    event: Mapped[OutboxEvent] = relationship(back_populates="deliveries")
    webhook: Mapped[Webhook] = relationship()


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["transaction_id"], ["bank_transactions.id"], name="fk_matches_transaction"
        ),
        PrimaryKeyConstraint("id", name="pk_matches"),
        Index("ix_matches_status", "status", mssql_clustered=False),
        Index("ix_matches_transaction", "transaction_id", "status", mssql_clustered=False),
    )

    id: Mapped[int] = mapped_column(
        Integer, Identity(start=1, increment=1), primary_key=True, autoincrement=True
    )
    transaction_id: Mapped[int] = mapped_column(Integer, nullable=False)
    match_rule: Mapped[str] = mapped_column(Unicode(40), nullable=False)
    rules_version: Mapped[str] = mapped_column(Unicode(20), nullable=False)
    confidence: Mapped[decimal.Decimal] = mapped_column(DECIMAL(4, 3), nullable=False)
    explanation: Mapped[str] = mapped_column(Unicode(1000), nullable=False)
    status: Mapped[str] = mapped_column(Unicode(10), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=text("(sysutcdatetime())")
    )
    category: Mapped[str | None] = mapped_column(Unicode(40))
    decided_by: Mapped[str | None] = mapped_column(Unicode(100))
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DATETIME2)
    note: Mapped[str | None] = mapped_column(Unicode(1000))


class MatchItem(Base):
    __tablename__ = "match_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["match_id"], ["matches.id"], ondelete="CASCADE", name="fk_match_items_match"
        ),
        ForeignKeyConstraint(["open_item_id"], ["open_items.id"], name="fk_match_items_item"),
        PrimaryKeyConstraint("match_id", "open_item_id", name="pk_match_items"),
        Index("ix_match_items_item", "open_item_id", mssql_clustered=False),
    )

    match_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    open_item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
