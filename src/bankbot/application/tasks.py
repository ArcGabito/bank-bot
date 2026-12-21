"""Tareas de BankBot compartidas por el programador y los workers."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from bankbot.application import events
from bankbot.application.jobs import PermanentJobError, TaskRegistry
from bankbot.application.service import previous_months
from bankbot.errors import BankBotError
from bankbot.infrastructure.db.backup import create_backup
from bankbot.infrastructure.db.lock import run_lock

if TYPE_CHECKING:
    from bankbot.context import AppContext

registry = TaskRegistry()


@registry.task("bot.cycle", queue="ingest")
def cycle(ctx: AppContext, payload: dict[str, Any]) -> dict[str, Any]:
    result = ctx.run_cycle(trigger=payload.get("trigger", "scheduled"))
    if result.status == "failed":
        raise BankBotError(result.error or "Falló el ciclo")
    return {"run_id": result.run_id, "status": result.status}


@registry.task("inbox.collect", queue="ingest")
def collect(ctx: AppContext, payload: dict[str, Any]) -> dict[str, Any]:
    run = ctx.config.run
    if not run.inbox_dir:
        raise PermanentJobError("Falta BANKBOT_INBOX_DIR")
    with run_lock(ctx.db):
        return ctx.service.import_folder(Path(run.inbox_dir), recursive=run.recursive).as_dict()


@registry.task("invoicebot.sync", queue="ingest")
def sync(ctx: AppContext, payload: dict[str, Any]) -> dict[str, int]:
    client = ctx.invoicebot_client()
    if not client:
        raise PermanentJobError("Falta BANKBOT_INVOICEBOT_URL")
    try:
        months = previous_months(ctx.config.today(), ctx.config.invoicebot.months_back)
        return ctx.service.sync_invoicebot(client, months)
    finally:
        client.http.close()


@registry.task("matching.run", queue="match")
def match(ctx: AppContext, payload: dict[str, Any]) -> dict[str, Any]:
    with run_lock(ctx.db):
        return ctx.service.run_matching().as_dict()


@registry.task("reports.reconciliation")
def report(ctx: AppContext, payload: dict[str, Any]) -> dict[str, str]:
    month = ctx.config.today()[:7]
    path = Path(ctx.config.export_dir) / f"conciliacion-{month}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ctx.reconciliation_report(month))
    return {"path": str(path)}


@registry.task("db.backup")
def backup(ctx: AppContext, payload: dict[str, Any]) -> dict[str, str]:
    cfg = ctx.config.backup
    return {"path": create_backup(ctx.db, cfg.dir, retention=cfg.retention).path}


@registry.task("jobs.purge")
def purge(ctx: AppContext, payload: dict[str, Any]) -> dict[str, int]:
    days = ctx.config.schedule.job_retention_days
    return {"removed": ctx.job_repository.purge(older_than_days=days)}


@registry.task("webhooks.sweep")
def sweep(ctx: AppContext, payload: dict[str, Any]) -> dict[str, int]:
    return {"enqueued": events.dispatch(ctx)}


@registry.task("webhooks.deliver", max_attempts=events.MAX_DELIVERY_ATTEMPTS)
def deliver(ctx: AppContext, payload: dict[str, Any]) -> dict[str, Any]:
    return events.deliver(ctx, int(payload["delivery_id"]))
