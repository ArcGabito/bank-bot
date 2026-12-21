"""API REST (FastAPI) y pantalla de conciliación de BankBot."""

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from bankbot import __version__
from bankbot.api.security import (
    LoginThrottle,
    Principal,
    authenticate_request,
    client_ip,
    cookie_name,
    is_secure_request,
    require_write,
)
from bankbot.application.service import CATEGORIES
from bankbot.application.users import authenticate
from bankbot.context import AppContext
from bankbot.errors import BankBotError, ConfigError, LockedError, UserError, error_message
from bankbot.infrastructure.db.migration import schema_status
from bankbot.infrastructure.parsers import SUPPORTED_EXTENSIONS
from bankbot.infrastructure.reports import balance_continuity

_HERE = Path(__file__).parent
_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


def _default(value: Any) -> Any:
    if isinstance(value, datetime):
        return (
            (value if value.tzinfo else value.replace(tzinfo=UTC))
            .isoformat()
            .replace("+00:00", "Z")
        )
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "as_dict"):
        return value.as_dict()
    raise TypeError(type(value).__name__)


class ApiResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(
            content, ensure_ascii=False, default=_default, separators=(",", ":")
        ).encode()


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/docs"):
            h.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            )
        if request.url.scheme == "https":
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response


class LoginBody(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=300)


class DecisionBody(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class ManualMatchBody(BaseModel):
    open_item_ids: list[int] = Field(min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=1000)


class ClassifyBody(BaseModel):
    category: str
    note: str | None = Field(default=None, max_length=1000)


class OpenItemIn(BaseModel):
    external_id: str | None = Field(default=None, max_length=100)
    kind: str = Field(description="receivable (por cobrar) o payable (por pagar)")
    document_number: str = Field(max_length=60)
    counterparty: str | None = Field(default=None, max_length=300)
    counterparty_tax_id: str | None = Field(default=None, max_length=20)
    issue_date: date | None = None
    due_date: date | None = None
    currency: str = Field(default="PEN", pattern=r"^[A-Z]{3}$")
    amount: Decimal = Field(gt=0, description="Importe pendiente")
    reference: str | None = Field(default=None, max_length=200)


class OpenItemsBody(BaseModel):
    source: str = Field(default="api", max_length=30)
    items: list[OpenItemIn] = Field(min_length=1, max_length=5000)


def create_app(context: AppContext | None = None) -> FastAPI:
    ctx = context or AppContext()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            ctx.ensure_schema()
        except Exception as error:
            ctx.logger.error("la base de datos no está lista: %s", error_message(error))
        yield
        ctx.close()

    app = FastAPI(
        title="BankBot API",
        version=__version__,
        description="Conciliación bancaria automática: extractos (Excel/CSV, camt.053, MT940) contra cuentas por cobrar y por pagar.",
        lifespan=lifespan,
        default_response_class=ApiResponse,
        docs_url="/docs" if ctx.config.serve.api_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if ctx.config.serve.api_docs else None,
    )
    app.state.context = ctx
    app.state.throttle = LoginThrottle()
    app.add_middleware(SecurityHeaders)
    app.mount("/static", StaticFiles(directory=_HERE / "static"), name="static")
    templates = Jinja2Templates(directory=_HERE / "templates")

    @app.exception_handler(BankBotError)
    async def bot_error(_: Request, error: BankBotError) -> Response:
        status = (
            409
            if isinstance(error, LockedError)
            else 400
            if error.exit_code == 2 or isinstance(error, ConfigError | UserError)
            else 500
        )
        return ApiResponse({"detail": error.message, "code": error.code}, status_code=status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> Response:
        return ApiResponse(
            {"detail": "Datos no válidos", "errors": error.errors()}, status_code=422
        )

    Auth = Annotated[Principal, Depends(authenticate_request)]

    def writer(principal: Auth) -> Principal:
        return require_write(principal)

    Writer = Annotated[Principal, Depends(writer)]

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> Response:
        try:
            status = schema_status(ctx.db)
            ctx.queue.ping()
            ready = not status["pending"] and not status["ahead"]
            return ApiResponse(
                {"status": "ok" if ready else "migrating", "schema": status},
                status_code=200 if ready else 503,
            )
        except Exception as error:
            return ApiResponse({"status": "error", "detail": error_message(error)}, status_code=503)

    @app.get("/", include_in_schema=False, response_model=None)
    def index(request: Request) -> Response:
        try:
            principal = authenticate_request(request)
        except HTTPException:
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(
            request,
            "review.html",
            {"version": __version__, "user": principal, "csrf": principal.csrf},
        )

    @app.get("/login", include_in_schema=False, response_class=HTMLResponse)
    def login_page(request: Request) -> Response:
        return templates.TemplateResponse(request, "login.html", {"version": __version__})

    @app.post("/api/v1/auth/login", tags=["auth"])
    def login(body: LoginBody, request: Request) -> Response:
        ip = client_ip(request)
        username = body.username.strip().lower()
        keys = [f"ip:{ip}", f"user:{username}"]
        throttle: LoginThrottle = app.state.throttle
        if throttle.is_locked(keys):
            raise HTTPException(429, "Demasiados intentos fallidos. Espera 15 minutos.")
        user = authenticate(ctx.users, username, body.password)
        if not user:
            throttle.record_failure(keys)
            raise HTTPException(401, "Usuario o contraseña incorrectos")
        throttle.clear(keys)
        hours = ctx.config.serve.session_hours
        token, csrf = ctx.users.create_session(user["id"], hours=hours, ip=ip)
        secure = is_secure_request(request, ctx.config.serve.cookie_secure)
        response = ApiResponse({"ok": True, "csrf": csrf, "user": user["username"]})
        response.set_cookie(
            cookie_name(secure),
            token,
            max_age=hours * 3600,
            httponly=True,
            samesite="strict",
            secure=secure,
            path="/",
        )
        return response

    @app.post("/api/v1/auth/logout", tags=["auth"])
    def logout(request: Request, principal: Auth) -> Response:
        ctx.users.delete_session(principal.session_token)
        secure = is_secure_request(request, ctx.config.serve.cookie_secure)
        response = ApiResponse({"ok": True})
        response.delete_cookie(
            cookie_name(secure), path="/", secure=secure, httponly=True, samesite="strict"
        )
        return response

    @app.get("/api/v1/status", tags=["consultas"])
    def status(_: Auth) -> dict[str, Any]:
        return {
            "summary": ctx.repository.status_summary(),
            "runs": ctx.repository.list_bot_runs(10),
            "categories": CATEGORIES,
        }

    @app.post("/api/v1/statements", tags=["extractos"], status_code=201)
    async def upload_statements(
        principal: Writer,
        files: Annotated[list[UploadFile], File()],
        account: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        """Extractos en Excel/CSV de banca por internet, camt.053 (XML) o MT940."""
        limit = ctx.config.serve.upload_max_mb * 1024 * 1024
        now = datetime.now(UTC)
        folder = (
            Path(ctx.config.upload_dir)
            / now.strftime("%Y-%m")
            / f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"
        )
        results = []
        for upload in files:
            name = Path(upload.filename or "extracto").name
            if Path(name).suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise HTTPException(415, f"Formato no soportado: {name}")
            content = await upload.read(limit + 1)
            if len(content) > limit:
                raise HTTPException(413, f"{name} supera {ctx.config.serve.upload_max_mb} MB")
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / name
            path.write_bytes(content)
            summary = await run_in_threadpool(
                ctx.service.import_statement, path, account=account, user=principal.signature
            )
            results.append({"file": name, **summary.as_dict()})
        return {"results": results}

    @app.get("/api/v1/transactions", tags=["extractos"])
    def transactions(
        _: Auth,
        status: str | None = None,
        account: str | None = None,
        month: Annotated[str | None, Query(pattern=_MONTH)] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        items, total = ctx.repository.search_transactions(
            status=status, account=account, month=month, limit=limit, offset=offset
        )
        return {"items": items, "total": total}

    @app.get("/api/v1/open-items", tags=["partidas"])
    def open_items(_: Auth, status: str | None = None, kind: str | None = None) -> dict[str, Any]:
        return {"items": ctx.repository.list_open_items(status=status, kind=kind)}

    @app.post("/api/v1/open-items", tags=["partidas"])
    def put_open_items(body: OpenItemsBody, _: Writer) -> dict[str, int]:
        """Alta o actualización de cuentas por cobrar/pagar desde el ERP (idempotente por external_id)."""
        items = [
            {**i.model_dump(exclude={"amount"}), "amount_cents": int(i.amount * 100)}
            for i in body.items
        ]
        return ctx.service.upsert_open_items(items, source=body.source)

    @app.post("/api/v1/match", tags=["conciliación"])
    def run_matching(principal: Writer) -> dict[str, Any]:
        return ctx.service.run_matching(user="bankbot").as_dict()

    @app.get("/api/v1/matches", tags=["conciliación"])
    def matches(_: Auth, status: str = "proposed") -> dict[str, Any]:
        return {"items": ctx.repository.list_matches(status)}

    @app.post("/api/v1/matches/{match_id}/confirm", tags=["conciliación"])
    def confirm(match_id: int, body: DecisionBody, principal: Writer) -> dict[str, Any]:
        return ctx.service.confirm(match_id, user=principal.signature, note=body.note)

    @app.post("/api/v1/matches/{match_id}/reject", tags=["conciliación"])
    def reject(match_id: int, body: DecisionBody, principal: Writer) -> dict[str, Any]:
        return ctx.service.reject(match_id, user=principal.signature, note=body.note)

    @app.post("/api/v1/matches/{match_id}/undo", tags=["conciliación"])
    def undo(match_id: int, body: DecisionBody, principal: Writer) -> dict[str, Any]:
        return ctx.service.undo(match_id, user=principal.signature, note=body.note)

    @app.post("/api/v1/transactions/{transaction_id}/match", tags=["conciliación"])
    def manual_match(
        transaction_id: int, body: ManualMatchBody, principal: Writer
    ) -> dict[str, Any]:
        return ctx.service.manual_match(
            transaction_id, body.open_item_ids, user=principal.signature, note=body.note
        )

    @app.post("/api/v1/transactions/{transaction_id}/classify", tags=["conciliación"])
    def classify(transaction_id: int, body: ClassifyBody, principal: Writer) -> dict[str, Any]:
        return ctx.service.classify(
            transaction_id, body.category, user=principal.signature, note=body.note
        )

    @app.get("/api/v1/balances", tags=["informes"])
    def balances(_: Auth, account: str | None = None) -> dict[str, Any]:
        return {"items": balance_continuity(ctx.repository.list_statements(account))}

    @app.get("/api/v1/reports/reconciliation", tags=["informes"], response_model=None)
    def report(
        _: Auth, month: Annotated[str, Query(pattern=_MONTH)], account: str | None = None
    ) -> Response:
        content = ctx.reconciliation_report(month, account)
        return Response(
            content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="conciliacion-{month}.xlsx"'},
        )

    @app.get("/api/v1/runs", tags=["bot"])
    def runs(_: Auth) -> dict[str, Any]:
        return {"items": ctx.repository.list_bot_runs(20)}

    @app.post("/api/v1/runs", tags=["bot"], status_code=202)
    def start_run(principal: Writer) -> dict[str, Any]:
        job = ctx.jobs.enqueue(
            "bot.cycle",
            {"trigger": "api"},
            dedupe_key="schedule:cycle",
            created_by=principal.signature,
        )
        return {"job_id": job.id, "created": job.created}

    @app.get("/api/v1/jobs/{job_id}", tags=["bot"])
    def job_status(job_id: int, _: Auth) -> dict[str, Any]:
        job = ctx.job_repository.get(job_id)
        if not job:
            raise HTTPException(404, "Trabajo desconocido")
        return {
            k: job[k] for k in ("id", "task", "status", "attempts", "created_at", "finished_at")
        }

    return app
