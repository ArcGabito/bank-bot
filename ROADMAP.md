# Plan por fases: BankBot

> **Objetivo**: que BankBot automatice la **tesorería** de una empresa peruana: traer los extractos de todos sus bancos, conciliarlos con las cuentas por cobrar y por pagar, cobrar a tiempo, preparar los pagos con doble aprobación, proyectar el flujo de caja y cerrar el mes con un reporte de conciliación auditable. Debe desplegarse con la misma imagen en un **VPS** (Docker Compose) o en **Azure Container Apps**.
>
> Stack: **Python 3.13 + uv · FastAPI · SQL Server / Azure SQL · Redis · colas (Dramatiq) · Docker**.

## Punto de partida

**Ya existe en código** (sin publicar en GitHub):

- Lectura de extractos Excel/CSV de banca por internet (BCP, BBVA, Interbank, Scotiabank, BanBif, cajas), ISO 20022 camt.053 y SWIFT MT940, con huella por movimiento para que reimportar no duplique.
- Partidas abiertas (por cobrar y por pagar) desde archivo, desde la API o sincronizadas con **invoice-bot** (`InvoiceBotClient`).
- Propuestas de conciliación 1 a 1 por importe, referencia, nombre y ventana de fechas, con confirmación, rechazo, deshacer, match manual y clasificación (ITF, comisiones, intereses).
- Saldos con continuidad entre extractos, reporte de conciliación en Excel, auditoría, usuarios, claves de API, API FastAPI y pantalla de revisión.
- Pruebas unitarias y de integración.

**Falta**: README real, `.env.example`, Dockerfile, `docker-compose.yml`, CI y documentación de despliegue (solo hay un `Caddyfile`), el primer push al repositorio, colas y Redis, multiempresa, conciliación N a N, cobranzas, pagos y flujo de caja.

## Arquitectura objetivo

```text
 bancos ─ SFTP host-to-host / correo / carga manual / API
                     │
          ┌──────────▼──────────┐   encola    ┌──────────────── Redis ────────────────┐
 Caddy ─► │ api (FastAPI) x N   │ ──────────► │ colas · caché · candados · rate limit │
 HTTPS    │ sin estado          │             └───┬───────────────────────▲───────────┘
          └──────────┬──────────┘                 │ consume               │ encola (cron)
                     │ lee/escribe                ▼                       │
                     │                 ┌────────────────────┐   ┌─────────┴──────────┐
                     └───────────────► │ SQL Server         │◄──│ worker(s) Dramatiq │
                                       │ fuente de verdad   │   │ scheduler (1 líder)│
                                       │ + outbox           │   └────────────────────┘
                                       └────────────────────┘
```

| Proceso | Comando | VPS (Docker Compose) | Azure Container Apps |
| --- | --- | --- | --- |
| `api` | `bankbot serve` | servicio `api` tras Caddy | Container App con ingress, escala por HTTP (mín. 1) |
| `worker` | `bankbot worker` | servicio `worker`, `--scale worker=N` | Container App sin ingress, escala de 0 a N con KEDA (`redis`) según la longitud de cola |
| `scheduler` | `bankbot scheduler` | 1 réplica, candado de líder en Redis | Container Apps Job programado: `bankbot schedule tick` cada 5 min |
| `migrate` | `bankbot db migrate` | `docker compose run --rm api db migrate` | Container Apps Job manual antes de cada revisión |
| Redis | — | `redis` con AOF y `noeviction` | Azure Managed Redis |
| SQL Server | — | perfil `sql` (Express) o servidor externo | Azure SQL serverless con identidad administrada |

### Decisiones técnicas

| Tema | Decisión | Motivo |
| --- | --- | --- |
| Dependencias | **uv** con `uv.lock`, `.python-version` y `[dependency-groups] dev` | Compilaciones reproducibles y rápidas |
| Colas | **Dramatiq + Redis** | Trabaja con hilos, como el código actual (pyodbc síncrono). Trae reintentos con backoff, DLQ, límites de tiempo, rate limiters sobre Redis y métricas Prometheus |
| Fuente de verdad | **SQL Server** | Los trabajos se registran en una tabla `jobs`; Redis solo guarda mensajes y progreso |
| Consistencia | **Outbox transaccional** | Un pago confirmado y su evento `payment.confirmed` se guardan juntos; si Redis cae, no se pierde nada |
| Importes | Céntimos enteros (`money.py` ya lo hace) y moneda ISO 4217 en cada fila | Sin errores de coma flotante |
| Datos sensibles | Cifrado de columnas o Always Encrypted para cuentas y CCI, y Dynamic Data Masking para roles de lectura | Los datos bancarios son el objetivo número uno de fraude |
| Modo sin Redis | `BANKBOT_QUEUE_BACKEND=inline` | Pruebas, desarrollo e instalaciones pequeñas en Windows |

### Colas de BankBot

| Cola | Actores | Límites |
| --- | --- | --- |
| `ingest` | `statements.fetch_sftp(connection_id)`, `statements.import(file_id)`, `fx.fetch(date)` | Un import por cuenta a la vez (candado en Redis) |
| `match` | `matching.run(account_id)`, `matching.learn(match_id)` | Uno por cuenta a la vez para evitar propuestas cruzadas |
| `sync` | `invoicebot.sync(company, month)`, `erp.sync_open_items(company)` | Rate limit por sistema externo |
| `payments` | `payments.build_batch(batch_id)`, `payments.export_file(batch_id)`, `payments.confirm_from_statement(tx_id)` | Concurrencia 1 por empresa |
| `default` | `collections.remind(company)`, `reports.reconciliation(account, month)`, `cashflow.forecast(company)`, `webhooks.deliver(event_id)`, `outbox.relay()`, `db.backup()` | — |

---

## Fase 0: Publicación y plataforma (uv, Redis, colas y despliegue)

**Objetivo**: publicar el código actual con la misma base técnica que invoice-bot, ya sobre colas.

- [ ] **README** completo (problema, arquitectura, CLI, API, despliegue), `.env.example` con todas las variables `BANKBOT_*`, `CHANGELOG.md` y `docs/` (formato de partidas, despliegue en VPS y en Azure). Primer push a `main`.
- [ ] **uv**: `uv.lock`, `.python-version` (3.13), grupo `dev` y `uv run` en scripts y documentación.
- [ ] **Dockerfile** multietapa con uv (`COPY --from=ghcr.io/astral-sh/uv:<versión fija>`, `uv sync --locked --no-dev`, caché de BuildKit), ODBC 18, usuario sin privilegios y `HEALTHCHECK`.
- [ ] **Redis + Dramatiq**: actores de la tabla anterior, comandos `bankbot worker` y `bankbot scheduler`, tabla `jobs` y `outbox_messages`.
- [ ] **API asíncrona**: `POST /api/v1/statements` y `POST /api/v1/runs` responden `202 Accepted` con `job_id`. Nuevo `GET /api/v1/jobs/{id}` y progreso por SSE. Cabecera `Idempotency-Key` en los POST.
- [ ] **Salud y métricas**: `/readyz` comprueba SQL Server, esquema y Redis. `/metrics` publica profundidad de cola, DLQ y duración por actor.
- [ ] **Docker Compose** (`api`, `worker`, `scheduler`, `redis`, perfiles `sql` y `proxy`) y **Bicep** para Container Apps (API, worker con KEDA, Job `scheduler`, Job `migrate`, Azure Managed Redis y Key Vault), igual que invoice-bot.
- [ ] **CI/CD**: `astral-sh/setup-uv`, ruff, mypy, pytest con SQL Server y Redis como servicios, imagen en GHCR, Trivy y despliegue con OIDC.

**Hecho cuando**: el repositorio tiene código, CI en verde y una imagen publicada; un extracto subido por la API se procesa en un worker; y la misma imagen corre en un VPS y en Container Apps.

## Fase 1: Multiempresa, multicuenta y segregación de funciones

**Objetivo**: varias empresas y cuentas, con los controles que pide una auditoría de tesorería.

- [ ] `companies` y `bank_accounts` (banco, número, CCI, moneda, cuenta contable, cuenta de detracciones del Banco de la Nación), con `company_id` en todas las tablas.
- [ ] **Roles**: tesorero (prepara), aprobador (aprueba pagos), contador (concilia y cierra), cobranzas y auditor (solo lectura). Permisos por empresa y por cuenta.
- [ ] **Maker-checker**: quien prepara un lote de pagos o un match manual no puede aprobarlo, y los cambios de cuentas bancarias de proveedores requieren una segunda persona.
- [ ] **SSO OIDC** (Microsoft Entra ID y Google Workspace), auditoría con tablas temporales de SQL Server y Row-Level Security por empresa.
- [ ] Cifrado de cuentas y CCI, y enmascarado para roles sin permiso.

**Hecho cuando**: ningún usuario puede preparar y aprobar el mismo lote, y cada cambio de una cuenta bancaria queda en el historial con quién lo pidió y quién lo aprobó.

## Fase 2: Ingesta automática de extractos

**Objetivo**: que nadie descargue extractos a mano.

- [ ] **SFTP host-to-host**: conexión por cuenta (clave SSH en Key Vault) y descarga programada de MT940 o camt.053 cada mañana y durante el día.
- [ ] Soporte de **camt.052** para extractos intradía.
- [ ] **Correo**: email-bot reenvía los extractos que mandan los bancos al buzón de tesorería (`POST /api/v1/statements`).
- [ ] **Carga manual** con arrastrar y soltar en la pantalla, para los bancos sin integración.
- [ ] **Controles de calidad**: alerta si falta el extracto de un día hábil, si el saldo inicial no coincide con el final anterior (la continuidad ya existe) o si una cuenta no tiene movimientos esperados.
- [ ] Tipo de cambio diario (SUNAT o SBS) para cuentas en dólares y para la conciliación entre monedas.

**Hecho cuando**: a las 9:00 de cada día hábil están importados los extractos del día anterior de todas las cuentas con integración, y faltar uno genera una alerta.

## Fase 3: Conciliación avanzada

**Objetivo**: conciliar automáticamente la gran mayoría de movimientos y explicar el resto.

- [ ] **1 a N y N a 1**: un depósito que paga varias facturas, varias transferencias para una factura, pagos parciales y pagos agrupados de un cliente.
- [ ] **Diferencias toleradas**: comisiones bancarias descontadas del abono, diferencias de cambio y redondeos. Generan su asiento de ajuste automáticamente.
- [ ] **Reglas configurables** desde la pantalla (sin código): "si la glosa contiene ITF, clasificar en la cuenta 6411", "abonos de X con referencia F001-… son de cliente Y".
- [ ] **Aprendizaje**: cada confirmación guarda la asociación contraparte → cliente o proveedor y la usa en las siguientes propuestas.
- [ ] **IA solo para glosas ambiguas**: propone con su justificación, nunca confirma sola.
- [ ] **Detracciones**: abonos en la cuenta del Banco de la Nación conciliados contra las detracciones de las facturas de venta.
- [ ] **Asientos contables** de la conciliación (cobro, pago, comisiones, ITF, diferencia de cambio), exportables al ERP (CSV, Concar o Siscont, y API para Vortex ERP u Odoo).

**Hecho cuando**: con extractos reales de un mes, el porcentaje de movimientos conciliados sin intervención se mide y supera la línea base, y cada movimiento sin conciliar tiene una sugerencia o un motivo.

## Fase 4: Cobranzas (cuentas por cobrar)

**Objetivo**: cobrar antes y saber siempre quién debe qué.

- [ ] **Antigüedad de saldos** por cliente (por vencer, de 1 a 30, de 31 a 60, de 61 a 90 y más de 90 días) y **DSO**.
- [ ] **Recordatorios escalonados** vía email-bot: 3 días antes del vencimiento, al vencer, a los 7, 15 y 30 días. Llevan estado de cuenta en PDF y se detienen solos cuando el cobro aparece en el extracto.
- [ ] **Promesas de pago** registradas por el gestor, con seguimiento automático si no se cumplen.
- [ ] **Abonos no identificados**: bandeja con sugerencias y, si hay pista del depositante, un correo para pedir el sustento.
- [ ] **Recaudación**: lectura de los archivos de recaudo de los bancos (pagos con código de cliente) y aplicación automática.
- [ ] Bloqueo de crédito sugerido al ERP para clientes con deuda vencida por encima de un umbral.

**Hecho cuando**: cada factura vencida recibe su recordatorio sin intervención y deja de recibirlos el mismo día en que se concilia su cobro.

## Fase 5: Pagos (cuentas por pagar)

**Objetivo**: pagar a tiempo, sin fraude y sin digitar en la banca por internet.

- [ ] **Propuesta de pago** semanal o diaria con las facturas aprobadas en invoice-bot, por vencimiento, prioridad del proveedor y saldo disponible por cuenta.
- [ ] **Doble aprobación** del lote con montos máximos por aprobador.
- [ ] **Archivos de pago masivo** por banco, con un adaptador por formato de banca empresarial (BCP, BBVA, Interbank, Scotiabank) que incluye haberes, proveedores y CTS.
- [ ] Archivo de **detracciones** para el Banco de la Nación.
- [ ] **Cuentas de proveedores** validadas (dígitos de control del CCI) y **alerta antifraude** si la cuenta cambió recientemente o llegó por correo (fraude BEC).
- [ ] **Confirmación automática**: al aparecer el cargo en el extracto, el pago se marca ejecutado, se emite `payment.confirmed` hacia invoice-bot y email-bot avisa al proveedor.
- [ ] Envío **host-to-host** del archivo de pagos, opcional y solo tras la doble aprobación. Por defecto, el archivo se descarga y se sube a la banca a mano.

**Hecho cuando**: un lote aprobado genera el archivo correcto del banco y, al día siguiente, sus pagos aparecen conciliados y las facturas marcadas como pagadas en invoice-bot.

## Fase 6: Flujo de caja y cierre mensual

- [ ] **Posición de caja diaria** consolidada por empresa, banco y moneda.
- [ ] **Proyección a 13 semanas**: cobros esperados (antigüedad de saldos e historial de cada cliente), pagos programados, recurrentes (planilla, alquileres, impuestos) y detracciones. Se compara lo real contra lo proyectado.
- [ ] Alertas de **saldo mínimo** y de sobregiro proyectado, por correo o por Teams y Slack mediante webhook.
- [ ] **Cierre de conciliación**: el contador firma la conciliación de cada cuenta y mes, que queda bloqueada para cambios. El paquete de auditoría en PDF y Excel incluye saldo según banco, según libros y las partidas conciliatorias.
- [ ] Vistas SQL para Power BI e indicadores: porcentaje de conciliación automática, DSO, días de caja, cobros y pagos por semana.

## Fase 7: Producción a escala

- [ ] **Observabilidad** con OpenTelemetry (FastAPI, Dramatiq, httpx y SQL) hacia Azure Monitor o Grafana. Alertas por DLQ, extractos faltantes y lotes de pago sin confirmar.
- [ ] **Alta disponibilidad y recuperación**: API con 2 o más réplicas, Redis con persistencia y réplica, Azure SQL con redundancia de zona o SQL Server con copias probadas, y un runbook con RPO y RTO.
- [ ] **Despliegues sin cortes** con revisiones de Container Apps (blue/green) o actualización gradual en el VPS, y migraciones como job previo.
- [ ] **Seguridad**: Renovate o Dependabot para `uv.lock`, Trivy, SBOM, OWASP ASVS nivel 2, registro inmutable de aprobaciones de pago y revisión periódica de accesos.
- [ ] **Pruebas de carga**: 100 000 movimientos por mes por empresa como referencia.

---

## Integración con la suite de bots

Cada bot tiene **su propia base de datos** y se despliega por separado. Se comunican por **API REST con claves** y **webhooks firmados** (HMAC-SHA256) en formato CloudEvents, publicados desde la outbox.

| Evento | Emisor → receptor | Efecto |
| --- | --- | --- |
| `email.attachment.received` (extracto) | email-bot → **bank-bot** | Importa el extracto |
| `invoice.approved` | invoice-bot → **bank-bot** | Partida por pagar en la propuesta de pagos |
| `payment.confirmed` | **bank-bot** → invoice-bot, email-bot | Factura pagada y aviso al proveedor |
| `receivable.overdue` | **bank-bot** → email-bot | Recordatorio de cobranza con estado de cuenta |
| `cash.low_balance` | **bank-bot** → email-bot | Alerta a tesorería |
