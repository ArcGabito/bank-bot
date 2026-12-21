"""Contexto de la aplicación (CLI, API y Job) y el ciclo RPA."""

from __future__ import annotations

import getpass
import logging
import os
import socket
import threading
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bankbot.application.service import InvoiceBotClient, Service, previous_months
from bankbot.config import Config, load_config
from bankbot.errors import ConfigError, ExitCode, error_message
from bankbot.infrastructure.db.backup import create_backup, is_backup_due
from bankbot.infrastructure.db.connection import Database
from bankbot.infrastructure.db.lock import run_lock
from bankbot.infrastructure.db.migration import MigrationResult, run_migrations, schema_status
from bankbot.infrastructure.db.repository import Repository
from bankbot.infrastructure.db.user_repository import UserRepository
from bankbot.infrastructure.reports import balance_continuity, reconciliation_xlsx
from bankbot.logging_setup import configure_logging

if TYPE_CHECKING:
    from bankbot.application.jobs import JobQueue, Jobs
    from bankbot.infrastructure.db.job_repository import JobRepository
    from bankbot.infrastructure.queue import RateLimiter


@dataclass
class RunResult:
    run_id: int
    status: str
    exit_code: int
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


class AppContext:
    def __init__(
        self, config: Config | None = None, *, verbose: bool = False, reviewer: str | None = None
    ):
        self._config = config
        self._verbose = verbose
        self._reviewer = reviewer
        self._schema_checked = False
        self._schema_lock = threading.Lock()
        self._limiters: dict[str, RateLimiter] = {}
        self._limiters_lock = threading.Lock()

    @cached_property
    def config(self) -> Config:
        return self._config or load_config()

    @cached_property
    def logger(self) -> logging.Logger:
        return configure_logging(self.config.log, verbose=self._verbose)

    @property
    def reviewer(self) -> str:
        if self._reviewer or self.config.reviewer:
            return str(self._reviewer or self.config.reviewer)
        try:
            return getpass.getuser()
        except (OSError, KeyError):
            return "bankbot"

    @cached_property
    def db(self) -> Database:
        from bankbot.infrastructure import telemetry

        database = Database.from_config(self.config.db, self.config.env, app_name="BankBot")
        telemetry.setup("app", engine=database.engine)
        return database

    def ensure_schema(self, *, migrate: bool | None = None) -> MigrationResult | None:
        """Aplica las migraciones pendientes una vez por proceso (los workers pasan False)."""
        if migrate is None:
            migrate = self.config.db.auto_migrate
        with self._schema_lock:
            if self._schema_checked:
                return None
            status = schema_status(self.db)
            if status["ahead"]:
                raise ConfigError(
                    "La base de datos tiene un esquema más nuevo que esta versión de BankBot"
                )
            result = None
            if status["pending"]:
                if not migrate:
                    raise ConfigError(
                        "La base de datos necesita migraciones: ejecuta `bankbot db migrate`"
                    )
                result = run_migrations(
                    self.db,
                    backup=self._migration_backup
                    if status["current"] and not self.db.is_azure_sql()
                    else None,
                )
            self._schema_checked = True
            return result

    def _migration_backup(self, label: str) -> str | None:
        return create_backup(self.db, self.config.backup.dir, label=label).path

    @cached_property
    def repository(self) -> Repository:
        self.ensure_schema()
        return Repository(self.db)

    @cached_property
    def users(self) -> UserRepository:
        self.ensure_schema()
        return UserRepository(self.db)

    # --- Trabajos en cola ---------------------------------------------------------

    @cached_property
    def job_repository(self) -> JobRepository:
        from bankbot.infrastructure.db.job_repository import JobRepository

        self.ensure_schema()
        return JobRepository(self.db)

    @cached_property
    def redis(self) -> Any:
        """Cliente de Redis (BANKBOT_REDIS_URL); None con la cola inline."""
        url = self.config.secret("BANKBOT_REDIS_URL")
        if not url:
            return None
        from bankbot.infrastructure.queue.redis_queue import create_redis_client

        return create_redis_client(url)

    @cached_property
    def queue(self) -> JobQueue:
        from bankbot.application.tasks import registry

        if self.config.queue.backend == "redis":
            from bankbot.infrastructure.queue.redis_queue import RedisQueue

            if self.redis is None:
                raise ConfigError("BANKBOT_QUEUE_BACKEND=redis requiere BANKBOT_REDIS_URL")
            redis_queue = RedisQueue(
                client=self.redis, namespace=self.config.queue.namespace, registry=registry
            )
            redis_queue.bind(self._execute_job)
            return redis_queue
        from bankbot.infrastructure.queue import InlineQueue

        return InlineQueue(self._execute_job)

    def _execute_job(self, job_id: int) -> str:
        return self.jobs.execute(job_id)

    @cached_property
    def jobs(self) -> Jobs:
        from bankbot.application.jobs import Jobs
        from bankbot.application.tasks import registry

        return Jobs(
            repository=self.job_repository,
            queue=self.queue,
            registry=registry,
            context=self,
            default_max_attempts=self.config.queue.job_max_attempts,
            logger=self.logger,
        )

    def api_limiter(self, who: str) -> RateLimiter | None:
        """Límite de peticiones por minuto de una clave de API o persona (None = sin límite)."""
        from bankbot.infrastructure.queue import RateLimiter

        per_minute = int(self.config.env.get("BANKBOT_API_RATE_PER_MINUTE") or 0)
        if per_minute <= 0:
            return None
        key = f"{self.config.queue.namespace}:rate:api:{who}"
        with self._limiters_lock:
            if key not in self._limiters:
                self._limiters[key] = RateLimiter(key, per_minute, redis_client=self.redis)
            return self._limiters[key]

    def public_url(self, path: str) -> str:
        return f"{self.config.public_url or ''}{path}"

    @cached_property
    def http(self) -> Any:
        """Cliente HTTP para webhooks (se puede reemplazar en pruebas)."""
        import httpx

        return httpx.Client(timeout=15, follow_redirects=False)

    @property
    def service(self) -> Service:
        return Service(self.repository, self.config, self.logger)

    def invoicebot_client(self) -> InvoiceBotClient | None:
        link = self.config.invoicebot
        if not link.url:
            return None
        key = self.config.secret("BANKBOT_INVOICEBOT_API_KEY")
        if not key:
            raise ConfigError(
                "Define BANKBOT_INVOICEBOT_API_KEY (una clave de solo lectura de InvoiceBot)"
            )
        return InvoiceBotClient(link.url, key)

    def reconciliation_report(self, month: str, account: str | None = None) -> bytes:
        data = self.repository.report_rows(month=month, account=account)
        balances = balance_continuity(self.repository.list_statements(account))
        return reconciliation_xlsx(data, month=month, account=account, balances=balances)

    def run_cycle(self, *, trigger: str = "manual") -> RunResult:
        """Importar extractos y partidas → sincronizar InvoiceBot → conciliar → informe → copia."""
        config = self.config
        if not config.run.inbox_dir:
            raise ConfigError("Define BANKBOT_INBOX_DIR: la carpeta donde llegan los extractos")
        inbox = Path(config.run.inbox_dir)
        with run_lock(self.db):
            repo = self.repository
            repo.close_abandoned_bot_runs()
            run_id = repo.start_bot_run(trigger=trigger, host=socket.gethostname(), pid=os.getpid())
            summary: dict[str, Any] = {}
            status, code, error = "success", int(ExitCode.OK), None
            try:
                service = self.service
                inbox.mkdir(parents=True, exist_ok=True)
                imported = service.import_folder(
                    inbox, recursive=config.run.recursive, user="bankbot"
                )
                summary["import"] = imported.as_dict()
                items_dir = inbox / "partidas"
                summary["open_items"] = {"inserted": 0, "updated": 0, "unchanged": 0, "failed": 0}
                if items_dir.is_dir():
                    for path in sorted(items_dir.iterdir()):
                        if path.suffix.lower() not in (".csv", ".xlsx", ".xlsm"):
                            continue
                        try:
                            for k, v in service.import_open_items_file(
                                path, source=f"archivo:{path.stem}"
                            ).items():
                                summary["open_items"][k] += v
                        except Exception as item_error:
                            summary["open_items"]["failed"] += 1
                            self.logger.warning(
                                "partidas no importadas de %s: %s",
                                path.name,
                                error_message(item_error),
                            )
                client = self.invoicebot_client()
                if client:
                    try:
                        summary["invoicebot"] = service.sync_invoicebot(
                            client, previous_months(config.today(), config.invoicebot.months_back)
                        )
                    except Exception as sync_error:
                        summary["invoicebot"] = {"error": error_message(sync_error)}
                summary["matching"] = service.run_matching().as_dict()
                if config.run.export:
                    month = config.today()[:7]
                    path = Path(config.export_dir) / f"conciliacion-{month}.xlsx"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(self.reconciliation_report(month))
                    summary["report"] = str(path)
                if (
                    config.backup.on_cycle
                    and not self.db.is_azure_sql()
                    and is_backup_due(self.db, config.backup.interval_hours)
                ):
                    summary["backup"] = create_backup(
                        self.db, config.backup.dir, retention=config.backup.retention
                    ).path
                problems = (
                    imported.failed
                    or imported.balance_warnings
                    or summary["open_items"]["failed"]
                    or (
                        isinstance(summary.get("invoicebot"), dict)
                        and "error" in summary["invoicebot"]
                    )
                )
                if problems:
                    status, code = "partial", config.run.partial_exit_code
            except Exception as cycle_error:
                status, code, error = (
                    "failed",
                    int(ExitCode.GENERAL_ERROR),
                    error_message(cycle_error),
                )
                self.logger.exception("ciclo fallido: %s", error)
            finally:
                repo.finish_bot_run(
                    run_id, status=status, exit_code=code, summary=summary, error=error
                )
            return RunResult(run_id, status, code, summary, error)

    def close(self) -> None:
        if "redis" in self.__dict__ and self.redis is not None:
            self.redis.close()
        if "http" in self.__dict__:
            self.http.close()
        if "db" in self.__dict__:
            self.db.dispose()
