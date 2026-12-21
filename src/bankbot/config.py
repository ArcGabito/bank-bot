"""Configuración de BankBot desde variables de entorno (y un archivo .env).

Los secretos (contraseñas, claves) no se guardan en la configuración: solo si
están definidos; se leen del entorno en el momento de usarlos.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

from bankbot.errors import ConfigError

LOG_LEVELS = ("debug", "info", "warning", "error", "critical")


@dataclass(frozen=True)
class DbConfig:
    connection_string: str | None
    driver: str
    server: str
    port: int | None
    name: str
    auth: str
    user: str | None
    password_set: bool
    managed_identity_client_id: str | None
    encrypt: bool
    trust_server_certificate: bool
    pool_size: int
    windows_login: str | None
    #: La API y la CLI migran el esquema al arrancar; con varias réplicas, false y `db migrate`.
    auto_migrate: bool = True


@dataclass(frozen=True)
class LogConfig:
    level: str
    dir: str | None
    retention_days: int
    format: str


@dataclass(frozen=True)
class BackupConfig:
    on_cycle: bool
    dir: str | None
    retention: int
    interval_hours: int


@dataclass(frozen=True)
class ServeConfig:
    host: str
    port: int
    tls_cert: str | None
    tls_key: str | None
    session_hours: int
    cookie_secure: str
    forwarded_allow_ips: str
    api_docs: bool
    upload_max_mb: int


@dataclass(frozen=True)
class RunConfig:
    inbox_dir: str | None
    recursive: bool
    export: bool
    interval_minutes: int
    partial_exit_code: int


@dataclass(frozen=True)
class MatchingConfig:
    #: Diferencia aceptada entre el movimiento y la partida (céntimos).
    tolerance_cents: int
    #: Días alrededor del vencimiento (o de la emisión) en que se busca el pago.
    date_window_days: int
    #: Confianza a partir de la cual una conciliación se confirma sola (0-1).
    auto_confirm: float
    #: Máximo de partidas que puede cubrir un solo movimiento (pago agrupado).
    max_group_size: int


@dataclass(frozen=True)
class QueueConfig:
    #: inline: en el mismo proceso · redis: Dramatiq + Redis (VPS, Azure)
    backend: str
    redis_url_set: bool
    namespace: str
    worker_threads: int
    job_max_attempts: int


@dataclass(frozen=True)
class ScheduleConfig:
    """Expresiones cron (zona de la empresa). Vacío u ``off`` = la tarea no se programa."""

    cycle: str | None
    collect: str | None
    invoicebot: str | None
    match: str | None
    report: str | None
    backup: str | None
    purge: str | None
    webhooks: str | None
    job_retention_days: int


@dataclass(frozen=True)
class InvoiceBotLink:
    """Integración con InvoiceBot: sus facturas aprobadas son cuentas por pagar."""

    url: str | None
    api_key_set: bool
    months_back: int


@dataclass(frozen=True)
class Config:
    data_dir: str
    export_dir: str
    upload_dir: str
    default_account: str | None
    default_currency: str
    db: DbConfig
    log: LogConfig
    backup: BackupConfig
    serve: ServeConfig
    run: RunConfig
    matching: MatchingConfig
    invoicebot: InvoiceBotLink
    queue: QueueConfig
    schedule: ScheduleConfig
    #: URL pública de la API (enlaces en los correos).
    public_url: str | None
    timezone: str
    reviewer: str | None
    env: Mapping[str, str] = field(repr=False, compare=False, default_factory=dict)

    def today(self) -> str:
        return datetime.now(ZoneInfo(self.timezone)).date().isoformat()

    def secret(self, name: str) -> str | None:
        return self.env.get(name) or None


class _Reader:
    def __init__(self, env: Mapping[str, str]):
        self.env = env
        self.errors: list[str] = []

    def text(self, name: str, default: str | None = None) -> str | None:
        value = self.env.get(name)
        return default if value is None or not value.strip() else value.strip()

    def is_set(self, name: str) -> bool:
        return bool((self.env.get(name) or "").strip())

    def integer(self, name: str, default: int, minimum: int, maximum: int) -> int:
        raw = self.text(name)
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            self.errors.append(f"{name}: debe ser un número entero (recibido: {raw!r})")
            return default
        if not minimum <= value <= maximum:
            self.errors.append(
                f"{name}: debe estar entre {minimum} y {maximum} (recibido: {value})"
            )
            return default
        return value

    def number(self, name: str, default: float, minimum: float, maximum: float) -> float:
        raw = self.text(name)
        if raw is None:
            return default
        try:
            value = float(raw)
        except ValueError:
            self.errors.append(f"{name}: debe ser un número (recibido: {raw!r})")
            return default
        if not minimum <= value <= maximum:
            self.errors.append(
                f"{name}: debe estar entre {minimum} y {maximum} (recibido: {value})"
            )
            return default
        return value

    def flag(self, name: str, default: bool) -> bool:
        raw = self.text(name)
        if raw is None:
            return default
        if raw.lower() in ("true", "1", "yes", "si", "sí"):
            return True
        if raw.lower() in ("false", "0", "no"):
            return False
        self.errors.append(f"{name}: usa true o false (recibido: {raw!r})")
        return default

    def choice(self, name: str, default: str, options: tuple[str, ...]) -> str:
        raw = (self.text(name) or default).lower()
        if raw not in options:
            self.errors.append(f"{name}: usa {' | '.join(options)} (recibido: {raw!r})")
            return default
        return raw


def load_env(cwd: Path | None = None) -> dict[str, str]:
    base = Path(cwd or Path.cwd())
    merged: dict[str, str] = {}
    env_file = Path(os.environ.get("BANKBOT_ENV_FILE", base / ".env"))
    if env_file.is_file():
        merged.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    merged.update(os.environ)
    return merged


def _resolve(cwd: Path, value: str | None) -> str | None:
    if value is None:
        return None
    path = Path(value).expanduser()
    return str(path if path.is_absolute() else (cwd / path).resolve())


def load_config(
    env: Mapping[str, str] | None = None,
    *,
    cwd: Path | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Config:
    cwd = Path(cwd or Path.cwd())
    env = load_env(cwd) if env is None else dict(env)
    overrides = dict(overrides or {})
    r = _Reader(env)
    data_dir = (
        _resolve(cwd, overrides.get("data_dir") or r.text("BANKBOT_DATA_DIR", "./data")) or ""
    )
    inbox_dir = _resolve(cwd, r.text("BANKBOT_INBOX_DIR"))
    db_user = r.text("BANKBOT_DB_USER")
    db_server = r.text("BANKBOT_DB_SERVER", "localhost") or "localhost"
    db_port: int | None
    if r.text("BANKBOT_DB_PORT") is None:
        db_port = None if "\\" in db_server else 1433
    else:
        db_port = r.integer("BANKBOT_DB_PORT", 1433, 1, 65535)
    tolerance_raw = r.text("BANKBOT_AMOUNT_TOLERANCE", "0.00") or "0.00"
    try:
        tolerance = round(float(tolerance_raw) * 100)
        if not 0 <= tolerance <= 100_000:
            raise ValueError
    except ValueError:
        r.errors.append("BANKBOT_AMOUNT_TOLERANCE: usa un importe como 0.00 o 1.00")
        tolerance = 0
    timezone = r.text("BANKBOT_TIMEZONE", r.text("TZ", "America/Lima")) or "America/Lima"
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        r.errors.append(f"BANKBOT_TIMEZONE: zona horaria desconocida {timezone!r}")
        timezone = "America/Lima"
    currency = (r.text("BANKBOT_DEFAULT_CURRENCY", "PEN") or "PEN").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        r.errors.append("BANKBOT_DEFAULT_CURRENCY: código ISO 4217 de 3 letras")
    tls_cert = _resolve(cwd, r.text("BANKBOT_SERVE_TLS_CERT"))
    tls_key = _resolve(cwd, r.text("BANKBOT_SERVE_TLS_KEY"))
    if bool(tls_cert) != bool(tls_key):
        r.errors.append("BANKBOT_SERVE_TLS_CERT y BANKBOT_SERVE_TLS_KEY van juntos")

    redis_url_set = r.is_set("BANKBOT_REDIS_URL")
    queue_backend = r.choice(
        "BANKBOT_QUEUE_BACKEND", "redis" if redis_url_set else "inline", ("inline", "redis")
    )
    if queue_backend == "redis" and not redis_url_set:
        r.errors.append("BANKBOT_QUEUE_BACKEND=redis requiere BANKBOT_REDIS_URL")
    namespace = r.text("BANKBOT_QUEUE_NAMESPACE", "bankbot") or "bankbot"
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", namespace):
        r.errors.append("BANKBOT_QUEUE_NAMESPACE: minúsculas, dígitos, - y _")

    from bankbot.domain.cron import CronError, parse_cron

    def cron(name: str, default: str | None) -> str | None:
        raw = r.text(name, default)
        if raw is None or raw.lower() in ("off", "none", "-"):
            return None
        try:
            parse_cron(raw)
        except CronError as error:
            r.errors.append(f"{name}: {error}")
            return None
        return raw

    run_interval = r.integer("BANKBOT_RUN_INTERVAL_MINUTES", 30, 1, 24 * 60)
    public_url = r.text("BANKBOT_PUBLIC_URL")
    if public_url and not re.match(r"^https?://", public_url):
        r.errors.append("BANKBOT_PUBLIC_URL: debe ser una URL http(s)")

    config = Config(
        data_dir=data_dir,
        export_dir=_resolve(cwd, r.text("BANKBOT_EXPORT_DIR", "./exports")) or "",
        upload_dir=_resolve(cwd, r.text("BANKBOT_UPLOAD_DIR"))
        or str(Path(inbox_dir or data_dir) / "api"),
        default_account=r.text("BANKBOT_DEFAULT_ACCOUNT"),
        default_currency=currency,
        db=DbConfig(
            connection_string=r.text("BANKBOT_DB_CONNECTION_STRING"),
            driver=r.text("BANKBOT_DB_DRIVER", "ODBC Driver 18 for SQL Server")
            or "ODBC Driver 18 for SQL Server",
            server=db_server,
            port=db_port,
            name=overrides.get("db_name") or r.text("BANKBOT_DB_NAME", "bankbot") or "bankbot",
            auth=r.choice(
                "BANKBOT_DB_AUTH",
                "sql" if db_user else "windows",
                ("sql", "windows", "managed-identity"),
            ),
            user=db_user,
            password_set=r.is_set("BANKBOT_DB_PASSWORD"),
            managed_identity_client_id=r.text("BANKBOT_DB_MI_CLIENT_ID", r.text("AZURE_CLIENT_ID")),
            encrypt=r.flag("BANKBOT_DB_ENCRYPT", True),
            trust_server_certificate=r.flag("BANKBOT_DB_TRUST_CERT", False),
            pool_size=r.integer("BANKBOT_DB_POOL_MAX", 10, 1, 100),
            windows_login=r.text("BANKBOT_DB_WINDOWS_LOGIN"),
            auto_migrate=r.flag("BANKBOT_AUTO_MIGRATE", True),
        ),
        log=LogConfig(
            level=r.choice("BANKBOT_LOG_LEVEL", "warning", (*LOG_LEVELS, "warn", "silent")),
            dir=_resolve(cwd, r.text("BANKBOT_LOG_DIR")),
            retention_days=r.integer("BANKBOT_LOG_RETENTION_DAYS", 30, 1, 3650),
            format=r.choice("BANKBOT_LOG_FORMAT", "text", ("text", "json")),
        ),
        backup=BackupConfig(
            on_cycle=r.flag("BANKBOT_RUN_BACKUP", True),
            dir=r.text("BANKBOT_BACKUP_DIR"),
            retention=r.integer("BANKBOT_BACKUP_RETENTION", 14, 1, 1000),
            interval_hours=r.integer("BANKBOT_BACKUP_INTERVAL_HOURS", 24, 1, 24 * 365),
        ),
        serve=ServeConfig(
            host=r.text("BANKBOT_SERVE_HOST", "127.0.0.1") or "127.0.0.1",
            port=r.integer("BANKBOT_SERVE_PORT", 4318, 1, 65535),
            tls_cert=tls_cert,
            tls_key=tls_key,
            session_hours=r.integer("BANKBOT_SERVE_SESSION_HOURS", 10, 1, 24 * 30),
            cookie_secure=r.choice(
                "BANKBOT_SERVE_COOKIE_SECURE", "auto", ("auto", "true", "false")
            ),
            forwarded_allow_ips=r.text("BANKBOT_FORWARDED_ALLOW_IPS", "127.0.0.1") or "127.0.0.1",
            api_docs=r.flag("BANKBOT_API_DOCS", True),
            upload_max_mb=r.integer("BANKBOT_UPLOAD_MAX_MB", 20, 1, 500),
        ),
        run=RunConfig(
            inbox_dir=inbox_dir,
            recursive=r.flag("BANKBOT_INBOX_RECURSIVE", True),
            export=r.flag("BANKBOT_RUN_EXPORT", True),
            interval_minutes=run_interval,
            partial_exit_code=r.integer("BANKBOT_RUN_PARTIAL_EXIT_CODE", 3, 0, 255),
        ),
        matching=MatchingConfig(
            tolerance_cents=tolerance,
            date_window_days=r.integer("BANKBOT_MATCH_DATE_WINDOW_DAYS", 45, 0, 365),
            auto_confirm=r.number("BANKBOT_MATCH_AUTO_CONFIRM", 0.95, 0.5, 1.01),
            max_group_size=r.integer("BANKBOT_MATCH_MAX_GROUP", 5, 1, 10),
        ),
        invoicebot=InvoiceBotLink(
            url=r.text("BANKBOT_INVOICEBOT_URL"),
            api_key_set=r.is_set("BANKBOT_INVOICEBOT_API_KEY"),
            months_back=r.integer("BANKBOT_INVOICEBOT_MONTHS", 3, 1, 24),
        ),
        queue=QueueConfig(
            backend=queue_backend,
            redis_url_set=redis_url_set,
            namespace=namespace,
            worker_threads=r.integer("BANKBOT_WORKER_THREADS", 4, 1, 64),
            job_max_attempts=r.integer("BANKBOT_JOB_MAX_ATTEMPTS", 5, 1, 50),
        ),
        # Con colas, el ciclo se reparte en tareas: por defecto se programan esas tareas.
        schedule=ScheduleConfig(
            cycle=cron("BANKBOT_SCHEDULE_CYCLE", None),
            collect=cron("BANKBOT_SCHEDULE_COLLECT", f"*/{min(run_interval, 59)} * * * *"),
            invoicebot=cron("BANKBOT_SCHEDULE_INVOICEBOT", "0 */2 * * *"),
            match=cron("BANKBOT_SCHEDULE_MATCH", "*/30 * * * *"),
            report=cron("BANKBOT_SCHEDULE_REPORT", "0 7 * * *"),
            backup=cron("BANKBOT_SCHEDULE_BACKUP", "0 2 * * *"),
            purge=cron("BANKBOT_SCHEDULE_PURGE", "30 3 * * *"),
            webhooks=cron("BANKBOT_SCHEDULE_WEBHOOKS", "*/5 * * * *"),
            job_retention_days=r.integer("BANKBOT_JOB_RETENTION_DAYS", 30, 1, 3650),
        ),
        public_url=public_url.rstrip("/") if public_url else None,
        timezone=timezone,
        reviewer=overrides.get("reviewer") or r.text("BANKBOT_USER"),
        env=env,
    )
    if r.errors:
        raise ConfigError("Configuración no válida:\n  - " + "\n  - ".join(r.errors))
    return config
