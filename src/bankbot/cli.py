"""CLI de BankBot (Typer).

Códigos de salida: 0 completado · 1 error general · 2 argumentos o configuración ·
3 ejecución parcial (archivos no importados o extractos con saldos que no cuadran).
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

import typer

from bankbot import __version__
from bankbot.config import load_config
from bankbot.context import AppContext
from bankbot.errors import BankBotError, ConfigError, ExitCode, LockedError, error_message
from bankbot.money import format_cents

app = typer.Typer(
    name="bankbot",
    help="Conciliación bancaria automática: extractos contra cuentas por cobrar y por pagar.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)
items_app = typer.Typer(
    help="Partidas abiertas (cuentas por cobrar y por pagar)", no_args_is_help=True
)
db_app = typer.Typer(help="Base de datos: init · migrate · status", no_args_is_help=True)
user_app = typer.Typer(help="Usuarios de la pantalla de conciliación", no_args_is_help=True)
key_app = typer.Typer(help="Claves de API para otros sistemas", no_args_is_help=True)
app.add_typer(items_app, name="items")
app.add_typer(db_app, name="db")
app.add_typer(user_app, name="user")
app.add_typer(key_app, name="apikey")


@dataclass
class Options:
    json: bool = False
    verbose: bool = False
    user: str | None = None
    _context: AppContext | None = field(default=None, repr=False)

    def context(self) -> AppContext:
        if self._context is None:
            config = load_config(overrides={"reviewer": self.user} if self.user else None)
            self._context = AppContext(config, verbose=self.verbose, reviewer=self.user)
        return self._context


OPTIONS = Options()


def _default(value: Any) -> Any:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "as_dict"):
        return value.as_dict()
    return str(value)


class Out:
    def __init__(self, json_mode: bool):
        self.json_mode = json_mode
        self.payload: Any = None

    def line(self, text: str = "") -> None:
        if not self.json_mode:
            typer.echo(text)

    def data(self, payload: Any) -> None:
        self.payload = payload

    def flush(self) -> None:
        if self.json_mode and self.payload is not None:
            typer.echo(json.dumps(self.payload, ensure_ascii=False, indent=2, default=_default))


def _run(fn: Callable[[AppContext, Out], int | None]) -> None:
    out = Out(OPTIONS.json)
    code: int = ExitCode.OK
    try:
        code = fn(OPTIONS.context(), out) or ExitCode.OK
        out.flush()
    except BankBotError as error:
        out.flush()
        typer.echo(f"Error: {error.message}", err=True)
        code = error.exit_code
    except KeyboardInterrupt:
        code = ExitCode.GENERAL_ERROR
    except Exception as error:
        if OPTIONS.verbose:
            raise
        typer.echo(
            f"Error inesperado: {error_message(error)} (usa --verbose para ver el detalle)",
            err=True,
        )
        code = ExitCode.GENERAL_ERROR
    finally:
        if OPTIONS._context is not None:
            OPTIONS._context.close()
            OPTIONS._context = None
    raise typer.Exit(int(code))


def _simple(action: Callable[[AppContext], Any], message: str) -> None:
    """Comando de una sola acción: la ejecuta, guarda el resultado para --json y avisa."""

    def command(ctx: AppContext, out: Out) -> int:
        out.data(action(ctx))
        out.line(message)
        return ExitCode.OK

    _run(command)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"BankBot {__version__}")
        raise typer.Exit()


@app.callback()
def main_options(
    json_output: Annotated[
        bool, typer.Option("--json", help="Salida JSON para automatización")
    ] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    user: Annotated[str | None, typer.Option(help="Quién firma las decisiones")] = None,
    version: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True)] = False,
) -> None:
    OPTIONS.json, OPTIONS.verbose, OPTIONS.user, OPTIONS._context = json_output, verbose, user, None


# --- Extractos y conciliación ---------------------------------------------------------


@app.command("import")
def import_command(
    paths: Annotated[
        list[Path], typer.Argument(exists=True, help="Archivos o carpetas de extractos")
    ],
    account: Annotated[str | None, typer.Option(help="Cuenta, si el archivo no la indica")] = None,
) -> None:
    """Importa extractos: Excel/CSV de banca por internet, camt.053 (XML) o MT940."""

    def command(ctx: AppContext, out: Out) -> int:
        service = ctx.service
        results = []
        code = ExitCode.OK
        for path in paths:
            summary = (
                service.import_folder(path, user=ctx.reviewer)
                if path.is_dir()
                else service.import_statement(path, account=account, user=ctx.reviewer)
            )
            results.append(summary)
            out.line(
                f"{path.name}: {summary.statements} extractos · {summary.new_transactions} movimientos nuevos "
                f"de {summary.transactions} · ya importados {summary.already_imported} · fallidos {summary.failed}"
            )
            for failure in summary.failures:
                out.line(f"  ✗ {failure['file']}: {failure['message']}")
            for warning in summary.balance_warnings:
                out.line(f"  ⚠ {warning}")
            if summary.failed or summary.balance_warnings:
                code = ExitCode.PARTIAL
        out.data(results)
        return code

    _run(command)


@items_app.command("import")
def items_import(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    source: Annotated[str, typer.Option(help="Origen (ERP, hoja de cobranzas…)")] = "archivo",
) -> None:
    """Carga partidas abiertas desde un CSV o Excel (documento, contraparte, RUC, vencimiento, importe…)."""

    def command(ctx: AppContext, out: Out) -> int:
        counts = ctx.service.import_open_items_file(path, source=source)
        out.line(
            f"Partidas: nuevas {counts['inserted']} · actualizadas {counts['updated']} · sin cambios {counts['unchanged']}"
        )
        out.data(counts)
        return ExitCode.OK

    _run(command)


@items_app.command("list")
def items_list(
    status: str = "open",
    kind: Annotated[str | None, typer.Option(help="receivable | payable")] = None,
) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        rows = ctx.repository.list_open_items(status=status, kind=kind)
        for r in rows:
            out.line(
                f"  #{r['id']} {'cobrar' if r['kind'] == 'receivable' else 'pagar '} {r['document_number']:<18} "
                f"{(r['counterparty'] or '')[:30]:<30} {r['currency']} {format_cents(r['open_amount_cents']):>12} vence {r['due_date']}"
            )
        out.data(rows)
        return ExitCode.OK

    _run(command)


@app.command()
def sync_invoicebot() -> None:
    """Trae de InvoiceBot las facturas por pagar (neto y detracción) de los últimos meses."""

    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.application.service import previous_months

        client = ctx.invoicebot_client()
        if client is None:
            raise ConfigError("Define BANKBOT_INVOICEBOT_URL y BANKBOT_INVOICEBOT_API_KEY")
        counts = ctx.service.sync_invoicebot(
            client, previous_months(ctx.config.today(), ctx.config.invoicebot.months_back)
        )
        out.line(
            f"InvoiceBot: nuevas {counts['inserted']} · actualizadas {counts['updated']} · sin cambios {counts['unchanged']}"
        )
        out.data(counts)
        return ExitCode.OK

    _run(command)


@app.command()
def match() -> None:
    """Concilia los movimientos pendientes: confirma los seguros y propone el resto."""

    def command(ctx: AppContext, out: Out) -> int:
        summary = ctx.service.run_matching(user="bankbot")
        out.line(
            f"Movimientos revisados: {summary.candidates} · confirmados {summary.confirmed} · clasificados "
            f"{summary.classified} · propuestos {summary.proposed} · sin pareja {summary.unmatched}"
        )
        out.data(summary)
        return ExitCode.OK

    _run(command)


@app.command()
def proposals() -> None:
    """Propuestas pendientes de confirmar."""

    def command(ctx: AppContext, out: Out) -> int:
        rows = ctx.repository.list_matches("proposed")
        for m in rows:
            docs = ", ".join(i["document_number"] for i in m["items"]) or m["category"]
            out.line(
                f"  #{m['id']} {m['booking_date']} {m['currency']} {format_cents(m['amount_cents']):>12} → {docs} "
                f"({m['rule']}, {round(float(m['confidence']) * 100)} %)"
            )
            out.line(f"      {m['description'][:90]}")
        if not rows:
            out.line("No hay propuestas pendientes.")
        out.data(rows)
        return ExitCode.OK

    _run(command)


@app.command()
def confirm(
    match_id: int, note: Annotated[str | None, typer.Option("--note", "-n")] = None
) -> None:
    """Confirma una propuesta."""
    _simple(
        lambda ctx: ctx.service.confirm(match_id, user=ctx.reviewer, note=note),
        f"Conciliación #{match_id} confirmada",
    )


@app.command()
def reject(match_id: int, note: Annotated[str | None, typer.Option("--note", "-n")] = None) -> None:
    """Rechaza una propuesta (no se vuelve a proponer la misma pareja)."""
    _simple(
        lambda ctx: ctx.service.reject(match_id, user=ctx.reviewer, note=note),
        f"Propuesta #{match_id} rechazada",
    )


@app.command()
def undo(match_id: int, note: Annotated[str, typer.Option("--note", "-n")]) -> None:
    """Deshace una conciliación confirmada."""
    _simple(
        lambda ctx: ctx.service.undo(match_id, user=ctx.reviewer, note=note),
        f"Conciliación #{match_id} deshecha",
    )


@app.command()
def assign(
    transaction_id: int,
    items: Annotated[list[int], typer.Argument(help="IDs de las partidas")],
    note: Annotated[str | None, typer.Option("--note", "-n")] = None,
) -> None:
    """Concilia a mano un movimiento con una o varias partidas."""

    def command(ctx: AppContext, out: Out) -> int:
        result = ctx.service.manual_match(transaction_id, items, user=ctx.reviewer, note=note)
        out.line(f"Movimiento #{transaction_id} conciliado (#{result['match_id']})")
        if result["unallocated_cents"]:
            out.line(f"  Sin aplicar: {format_cents(result['unallocated_cents'])}")
        out.data(result)
        return ExitCode.OK

    _run(command)


@app.command()
def classify(
    transaction_id: int,
    category: str,
    note: Annotated[str | None, typer.Option("--note", "-n")] = None,
) -> None:
    """Clasifica un movimiento sin partida (itf, comision_bancaria, intereses, transferencia_propia…)."""
    _simple(
        lambda ctx: ctx.service.classify(transaction_id, category, user=ctx.reviewer, note=note),
        f"Movimiento #{transaction_id}: {category}",
    )


@app.command()
def pending(
    month: Annotated[str | None, typer.Option(help="AAAA-MM")] = None, account: str | None = None
) -> None:
    """Movimientos sin conciliar."""

    def command(ctx: AppContext, out: Out) -> int:
        rows, total = ctx.repository.search_transactions(
            status="unmatched", month=month, account=account, limit=500
        )
        for t in rows:
            out.line(
                f"  #{t['id']} {t['booking_date']} {t['account']} {t['currency']} {format_cents(t['amount_cents']):>12}  {t['description'][:70]}"
            )
        out.line(f"Total sin conciliar: {total}")
        out.data(rows)
        return ExitCode.OK

    _run(command)


@app.command()
def report(
    month: Annotated[str, typer.Option(help="AAAA-MM")],
    account: str | None = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """Informe de conciliación en Excel (conciliados, pendientes, partidas y saldos)."""

    def command(ctx: AppContext, out: Out) -> int:
        target = output or Path(ctx.config.export_dir) / f"conciliacion-{month}.xlsx"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(ctx.reconciliation_report(month, account))
        out.line(f"Informe: {target}")
        out.data({"path": str(target)})
        return ExitCode.OK

    _run(command)


@app.command()
def balances(account: str | None = None) -> None:
    """Continuidad de saldos entre extractos (detecta extractos faltantes)."""

    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.infrastructure.reports import balance_continuity

        rows = balance_continuity(ctx.repository.list_statements(account))
        for r in rows:
            mark = "✓" if r["continuity"] == "ok" else "✗"
            out.line(
                f"  {mark} {r['account']} {r['period_start']}…{r['period_end']} inicial {format_cents(r['opening_balance_cents'])} "
                f"final {format_cents(r['closing_balance_cents'])}{' · ' + r['detail'] if r['detail'] else ''}"
            )
        out.data(rows)
        return ExitCode.PARTIAL if any(r["continuity"] != "ok" for r in rows) else ExitCode.OK

    _run(command)


@app.command()
def status() -> None:
    """Resumen de movimientos, partidas, conciliaciones y últimos ciclos."""

    def command(ctx: AppContext, out: Out) -> int:
        summary = ctx.repository.status_summary()
        out.line(f"Base de datos: {ctx.db.describe()}")
        out.line(f"Extractos: {summary['statements']}")
        out.line(f"Movimientos: {summary['transactions'] or 'ninguno'}")
        out.line(f"Partidas: {summary['open_items'] or 'ninguna'}")
        out.line(f"Conciliaciones: {summary['matches'] or 'ninguna'}")
        runs = ctx.repository.list_bot_runs(5)
        for r in runs:
            out.line(
                f"  ciclo #{r['id']} {r['started_at']:%Y-%m-%d %H:%M} UTC · {r['trigger']} · {r['status']}"
            )
        out.data({"summary": summary, "runs": runs})
        return ExitCode.OK

    _run(command)


@app.command()
def run(
    watch: Annotated[
        bool, typer.Option("--watch", help="Repite cada BANKBOT_RUN_INTERVAL_MINUTES")
    ] = False,
    trigger: Annotated[str, typer.Option(help="manual | scheduled | watch")] = "manual",
) -> None:
    """Ciclo RPA: importar extractos y partidas, sincronizar InvoiceBot, conciliar, informe y copia."""

    def cycle(ctx: AppContext, out: Out, kind: str) -> int:
        try:
            result = ctx.run_cycle(trigger=kind)
        except LockedError as error:
            out.line(f"Ciclo omitido: {error.message}")
            return ExitCode.OK
        s = result.summary
        imported = s.get("import", {})
        matching = s.get("matching", {})
        out.line(
            f"Ciclo #{result.run_id}: {result.status} · movimientos nuevos {imported.get('new_transactions', 0)} · "
            f"confirmados {matching.get('confirmed', 0)} · propuestos {matching.get('proposed', 0)} · sin pareja {matching.get('unmatched', 0)}"
        )
        if result.error:
            out.line(f"Error: {result.error}")
        out.data({"run_id": result.run_id, "status": result.status, "summary": s})
        return result.exit_code

    def command(ctx: AppContext, out: Out) -> int:
        if not watch:
            return cycle(ctx, out, trigger)
        while True:
            started = time.monotonic()
            try:
                cycle(ctx, out, "watch")
            except Exception as error:
                typer.echo(f"Error en el ciclo: {error_message(error)}", err=True)
            out.flush()
            time.sleep(
                max(5.0, ctx.config.run.interval_minutes * 60 - (time.monotonic() - started))
            )

    _run(command)


# --- Plataforma ---------------------------------------------------------------------


@app.command()
def serve(
    host: Annotated[str | None, typer.Option()] = None,
    port: Annotated[int | None, typer.Option()] = None,
    workers: Annotated[int, typer.Option(min=1, max=32)] = 1,
) -> None:
    """API REST y pantalla de conciliación (uvicorn)."""

    def command(ctx: AppContext, out: Out) -> int:
        import uvicorn

        config = ctx.config
        try:
            ctx.ensure_schema()
            if ctx.users.count_active() == 0:
                typer.echo(
                    "Aviso: crea un usuario con `bankbot user add <usuario>` para entrar.", err=True
                )
        except Exception as error:
            typer.echo(
                f"Aviso: la base de datos aún no está lista: {error_message(error)}", err=True
            )
        tls = bool(config.serve.tls_cert and config.serve.tls_key)
        typer.echo(
            f"BankBot {__version__} en {'https' if tls else 'http'}://{host or config.serve.host}:{port or config.serve.port}/",
            err=True,
        )
        ctx.close()
        uvicorn.run(
            "bankbot.api.main:app",
            host=host or config.serve.host,
            port=port or config.serve.port,
            workers=workers,
            proxy_headers=True,
            forwarded_allow_ips=config.serve.forwarded_allow_ips,
            ssl_certfile=config.serve.tls_cert if tls else None,
            ssl_keyfile=config.serve.tls_key if tls else None,
            log_level="info" if OPTIONS.verbose else "warning",
            server_header=False,
        )
        return ExitCode.OK

    _run(command)


@db_app.command("init")
def db_init() -> None:
    """Crea la base de datos (y el acceso de la aplicación) y aplica las migraciones."""

    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.infrastructure.db.admin import init_database

        result = init_database(ctx.config.db, ctx.config.env)
        out.line(
            f"Base de datos {ctx.config.db.name}: {'creada' if result.database_created else 'ya existía'}"
        )
        migration = ctx.ensure_schema(migrate=True)
        out.line(
            f"Migraciones aplicadas: {', '.join(migration.applied) if migration and migration.applied else 'ninguna (al día)'}"
        )
        out.data({"init": result.__dict__})
        return ExitCode.OK

    _run(command)


@db_app.command("migrate")
def db_migrate() -> None:
    def command(ctx: AppContext, out: Out) -> int:
        migration = ctx.ensure_schema(migrate=True)
        out.line(
            f"Migraciones aplicadas: {', '.join(migration.applied) if migration and migration.applied else 'ninguna (al día)'}"
        )
        return ExitCode.OK

    _run(command)


@db_app.command("status")
def db_status() -> None:
    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.infrastructure.db.migration import schema_status

        info = schema_status(ctx.db)
        out.line(f"{ctx.db.describe()} · esquema v{info['current']} de v{info['latest']}")
        out.data(info)
        return ExitCode.OK

    _run(command)


@app.command()
def backup() -> None:
    """Copia de seguridad verificada (no aplica en Azure SQL)."""

    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.infrastructure.db.backup import create_backup

        result = create_backup(ctx.db, ctx.config.backup.dir, retention=ctx.config.backup.retention)
        out.line(f"Copia verificada: {result.path}")
        return ExitCode.OK

    _run(command)


@user_app.command("add")
def user_add(
    username: str,
    name: Annotated[str | None, typer.Option("--name")] = None,
    password: Annotated[str | None, typer.Option()] = None,
) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.application.users import add_user

        result = add_user(ctx.users, username, display_name=name, password=password)
        out.line(f"Usuario {result.user['username']} creado.")
        if result.generated:
            out.line(f"Contraseña (se muestra una sola vez): {result.password}")
        return ExitCode.OK

    _run(command)


@user_app.command("list")
def user_list() -> None:
    def command(ctx: AppContext, out: Out) -> int:
        for u in ctx.users.list_users():
            out.line(
                f"  {u['username']} · {u['display_name']} · {'activo' if u['active'] else 'desactivado'}"
            )
        return ExitCode.OK

    _run(command)


@user_app.command("reset-password")
def user_reset(username: str) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.application.users import reset_password

        out.line(
            f"Nueva contraseña (se muestra una sola vez): {reset_password(ctx.users, username).password}"
        )
        return ExitCode.OK

    _run(command)


@user_app.command("disable")
def user_disable(username: str) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.application.users import set_user_active

        set_user_active(ctx.users, username, active=False)
        out.line(f"Usuario {username} desactivado.")
        return ExitCode.OK

    _run(command)


@key_app.command("create")
def apikey_create(
    name: str, scope: Annotated[str, typer.Option(help="read | write")] = "write"
) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        from bankbot.application.users import create_api_key

        key, row = create_api_key(ctx.users, name, scope=scope, created_by=ctx.reviewer)
        out.line(f"Clave {row['prefix']} ({scope}) para {row['name']} (no se vuelve a mostrar):")
        out.line(key)
        out.data({"key": key, **row})
        return ExitCode.OK

    _run(command)


@key_app.command("list")
def apikey_list() -> None:
    def command(ctx: AppContext, out: Out) -> int:
        for k in ctx.users.list_api_keys():
            out.line(
                f"  #{k['id']} {k['prefix']} · {k['name']} · {k['scope']} · {'activa' if k['active'] else 'revocada'}"
            )
        return ExitCode.OK

    _run(command)


@key_app.command("revoke")
def apikey_revoke(key: str) -> None:
    def command(ctx: AppContext, out: Out) -> int:
        if not ctx.users.revoke_api_key(key):
            raise ConfigError(f"No hay una clave activa {key}")
        out.line(f"Clave {key} revocada.")
        return ExitCode.OK

    _run(command)


@app.command()
def doctor() -> None:
    """Comprueba Python, SQL Server, esquema e integración con InvoiceBot."""

    def command(ctx: AppContext, out: Out) -> int:
        ok = True

        def check(name: str, fn: Callable[[], str]) -> None:
            nonlocal ok
            try:
                out.line(f"✓ {name}: {fn()}")
            except Exception as error:
                ok = False
                out.line(f"✗ {name}: {error_message(error)}")

        check("Python", lambda: sys.version.split()[0])
        check("SQL Server", ctx.db.ping)

        def schema() -> str:
            from bankbot.infrastructure.db.migration import schema_status

            info = schema_status(ctx.db)
            if info["pending"]:
                raise ConfigError(f"faltan migraciones: {', '.join(info['pending'])}")
            return f"esquema v{info['current']}"

        check("Esquema", schema)
        check("Cola", ctx.queue.ping)
        if ctx.config.invoicebot.url:

            def invoicebot_check() -> str:
                client = ctx.invoicebot_client()
                assert client is not None
                return f"{len(client.export_rows(ctx.config.today()[:7]))} facturas este mes"

            check("InvoiceBot", invoicebot_check)
        return ExitCode.OK if ok else ExitCode.GENERAL_ERROR

    _run(command)


@app.command()
def worker(
    queues: str = "ingest,match,default",
    threads: Annotated[int | None, typer.Option(min=1, max=64)] = None,
) -> None:
    """Atiende las colas indicadas de Dramatiq con Redis."""
    from bankbot.application.jobs import QUEUES
    from bankbot.infrastructure.queue.redis_queue import RedisQueue, run_worker

    def command(ctx: AppContext, out: Out) -> int:
        selected = [q.strip() for q in queues.split(",")]
        if set(selected).difference(QUEUES):
            raise ConfigError(f"Colas válidas: {', '.join(QUEUES)}")
        if not isinstance(ctx.queue, RedisQueue):
            raise ConfigError("El worker requiere BANKBOT_REDIS_URL y backend redis")
        ctx.ensure_schema(migrate=False)
        ctx.queue.ping()
        run_worker(
            ctx.queue,
            queues=selected,
            threads=threads or ctx.config.queue.worker_threads,
            logger=ctx.logger,
        )
        return ExitCode.OK

    _run(command)


@app.command()
def scheduler() -> None:
    """Encola tareas programadas y reenvía trabajos pendientes."""
    from bankbot.application.scheduler import run_scheduler

    def command(ctx: AppContext, out: Out) -> int:
        ctx.ensure_schema(migrate=False)
        run_scheduler(ctx)
        return ExitCode.OK

    _run(command)


schedule_app = typer.Typer(no_args_is_help=True)
app.add_typer(schedule_app, name="schedule")


@schedule_app.command("tick")
def schedule_tick() -> None:
    """Ejecuta una iteración del programador."""
    from bankbot.application.scheduler import tick

    def command(ctx: AppContext, out: Out) -> int:
        outcome = tick(ctx)
        out.data(outcome.as_dict())
        out.line(json.dumps(outcome.as_dict(), ensure_ascii=False))
        return ExitCode.GENERAL_ERROR if outcome.errors else ExitCode.OK

    _run(command)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
