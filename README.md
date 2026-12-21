# BankBot

![BankBot · Automatización de Tesorería](docs/WALLPAPER.png)

[![CI](https://github.com/ArcGabito/bank-bot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ArcGabito/bank-bot/actions/workflows/ci.yml)
[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green)](LICENSE.md)

**Aplicación web de conciliación bancaria para empresas peruanas.** BankBot importa movimientos de bancos y partidas de cuentas por cobrar o pagar, propone coincidencias y genera un informe de conciliación en Excel. Tesorería puede confirmar, rechazar o deshacer decisiones desde el navegador.

[Inicio rápido](#inicio-rápido) · [Arquitectura](#arquitectura) · [API REST](#api-rest) · [Guía de contribución](CONTRIBUTING.md) · [Seguridad](SECURITY.md) · [Plan empresarial](ROADMAP.md)

## Estado del producto

| Disponible | Alcance |
| --- | --- |
| Extractos | Excel y CSV con formatos reconocibles por cabeceras, ISO 20022 camt.053 y SWIFT MT940. Hay ejemplos sintéticos de BCP e Interbank en [las pruebas](tests/samples.py). |
| Partidas | CSV, Excel, API e importación de la exportación mensual de [InvoiceBot](https://github.com/ArcGabito/invoice-bot). |
| Conciliación | Importe, moneda, referencia, RUC, nombre y proximidad al vencimiento. Propuestas de pagos agrupados y parciales, clasificación de comisiones e ITF. |
| Revisión | Sesiones de usuario, claves de API, historial de decisiones, continuidad de saldos y reportes. |
| Automatización | Ciclos por carpeta, API o cron, trabajos persistidos en SQL Server y worker Dramatiq con Redis. |

El entorno incluido es de **desarrollo para una empresa**. El aislamiento multiempresa, los pagos con doble aprobación, las cobranzas y la proyección de caja están en el [roadmap](ROADMAP.md). BankBot no ordena transferencias bancarias.

## Despliegue en Linux

Los dos destinos de producción previstos usan la misma imagen `linux/amd64` publicada en GHCR. Promueve cada versión por digest. El flujo de CI valida las plantillas y publica la imagen. La activación en cada entorno es manual.

| Entorno | Servicios y acceso |
| --- | --- |
| [VPS Linux](docs/despliegue-vps.md) | Compose con Caddy para HTTPS, SQL Server externo, Redis persistente y un volumen compartido. |
| [Azure Container Apps](docs/despliegue-azure.md) | Bicep para API interna, worker, migración y programador. Requiere Azure SQL, Redis, Azure Files, identidades administradas, Key Vault y ACR existentes. |
| Desarrollo local | Compose en la raíz del repositorio, con SQL Server Developer y acceso por localhost. |

Las plantillas requieren validación en el destino antes de operar con datos reales. La instalación admite una empresa. Consulta los [controles de salida a producción](ROADMAP.md).

## Inicio rápido

Para desarrollo necesitas Linux con Bash, OpenSSL, Docker y Compose v2 o posterior, en un equipo compatible con SQL Server 2025 para Linux x86-64. El entorno inicia SQL Server Developer con `ACCEPT_EULA=Y`. Usa datos ficticios.

```bash
git clone https://github.com/ArcGabito/bank-bot.git
cd bank-bot
./scripts/setup-local.sh
docker compose exec api bankbot doctor
docker compose exec api bankbot user add tesoreria
```

Guarda la contraseña que muestra el último comando una sola vez. Abre [la bandeja de revisión](http://127.0.0.1:4318/) o [la documentación de la API](http://127.0.0.1:4318/docs).

El script genera `.env` con secretos aleatorios si todavía no existe. Si ya preparaste un archivo desde [.env.example](.env.example), completa las tres contraseñas antes de arrancar. Usa una contraseña hexadecimal para Redis. El proceso `migrate` crea la base y el usuario de aplicación, aplica el esquema y termina con código 0. Los servicios permanentes son `api`, `worker`, `scheduler`, `redis` y `sqlserver`.

### Instalaciones existentes con SQL Server 2022

Antes de reiniciar una instalación creada con SQL Server 2022, conserva la configuración y verifica tus copias de seguridad. Para seguir usando la base existente, añade esta línea a tu `.env` local antes de ejecutar Compose.

```dotenv
COMPOSE_FILE=docker-compose.yml:deploy/local/sql2022.yaml
```

Con el proyecto predeterminado, esta opción mantiene el volumen `bankbot_sql-data` y la imagen de 2022. Las instalaciones nuevas usan SQL Server 2025 con el volumen `bankbot_sql-data-2025`. La actualización del código no migra datos entre volúmenes. Para cambiar de versión, ensaya la restauración en una instancia independiente y comprueba los saldos antes de cambiar el entorno. El VPS y Azure usan bases externas.

### Primer ciclo con datos ficticios

Crea una partida por cobrar y un extracto de ejemplo en el volumen de desarrollo.

```bash
docker compose exec -T api sh -c 'cat > /data/inbox/partidas/demo.csv' <<'CSV'
Documento,Tipo,Contraparte,Moneda,Saldo
F001-00000123,cobrar,Cliente Demo,PEN,1180.00
CSV
docker compose exec -T api sh -c 'cat > /data/inbox/demo.csv' <<'CSV'
Cuenta Corriente Soles;200-3001234567
Fecha de operación;Fecha de proceso;Nro. de operación;Movimiento;Descripción;Cargo;Abono;Saldo contable
05/10/2026;05/10/2026;771;Abono;PAGO FACT F001-00000123;;1180,00;1180,00
CSV
docker compose exec api bankbot run
docker compose exec api bankbot status
docker compose exec api bankbot report --month 2026-10
mkdir -p exports
docker compose cp api:/data/exports/conciliacion-2026-10.xlsx ./exports/
```

Comprueba el abono de S/ 1 180 en el informe. Al repetir el ciclo, la huella del extracto permite reconocer la importación anterior. Las partidas requieren al menos `Documento` e `Importe` o `Saldo`. Usa `Tipo` con `cobrar` o `pagar` y especifica la moneda.

## Arquitectura

```text
Navegador / ERP ──► FastAPI ───► revisión, importación y reportes
                       │                         │
                  POST /runs                     │
                       ▼                         ▼
scheduler ───────► jobs en SQL Server ◄── movimientos y auditoría
                       │                         ▲
                 Redis (solo ID)                 │
                       ▼                         │
                 worker Dramatiq ───► ciclo ─────┘
                                      │
                 /data/inbox ─────────┴──► /data/exports
```

| Componente | Responsabilidad |
| --- | --- |
| [domain](src/bankbot/domain) | Reglas deterministas de conciliación y calendario. Importes en céntimos con moneda. |
| [application](src/bankbot/application) | Importación, propuestas, usuarios, catálogo de tareas y reintentos. |
| [infrastructure](src/bankbot/infrastructure) | SQLAlchemy, ODBC 18, archivos, Redis, telemetría y Excel. |
| [api](src/bankbot/api) y [CLI](src/bankbot/cli.py) | FastAPI, pantalla de revisión y automatización mediante Typer. |

La misma imagen Linux ejecuta los procesos de BankBot. El programador de Compose solicita un ciclo cada 30 minutos en `America/Lima`. Un candado de SQL Server evita ciclos simultáneos. La API importa extractos en la petición y envía los ciclos al worker. Fuera de Compose, el backend `inline` permite procesar trabajos en el mismo proceso.

## Configuración y operación

| Variable de Compose | Propósito |
| --- | --- |
| `BANKBOT_PORT` | Puerto local de la web y la API, por defecto 4318. |
| `BANKBOT_TIMEZONE`, `BANKBOT_DEFAULT_CURRENCY` | Zona horaria del calendario y moneda de partidas sin moneda. |
| `BANKBOT_MATCH_AUTO_CONFIRM` | Confianza mínima para confirmación automática, por defecto 0.95. |
| `BANKBOT_SCHEDULE_CYCLE` | Cron de cinco campos. Usa `off` para desactivar el ciclo periódico. |
| `BANKBOT_INVOICEBOT_URL`, `BANKBOT_INVOICEBOT_API_KEY`, `BANKBOT_INVOICEBOT_MONTHS` | URL base, clave de lectura y meses a importar desde `GET /api/v1/exports`. |

```bash
docker compose ps -a
docker compose logs --tail 50 worker scheduler
docker compose stop
docker compose up -d --wait
```

Para actualizar desde el código, vuelve a ejecutar `./scripts/setup-local.sh`. Los volúmenes conservan la base, Redis y los archivos. Eliminar los volúmenes borra esos datos. Las copias SQL automáticas están desactivadas en Compose local. Mantén `.env` fuera del repositorio y planifica las copias y la recuperación antes de utilizar información real.

## CLI

Ejecuta cada comando dentro de Compose con `docker compose exec api bankbot` seguido de los argumentos.

| Argumentos | Función |
| --- | --- |
| `import <archivo>` · `items import <archivo>` | Importar extractos o partidas. Las rutas corresponden al contenedor. |
| `sync-invoicebot` · `match` · `proposals` | Sincronizar facturas, conciliar y listar propuestas. |
| `confirm` · `reject` · `undo` · `classify` | Registrar decisiones. Consulta los parámetros con `--help`. |
| `balances` · `report --month AAAA-MM` · `status` | Consultar saldos, generar Excel y revisar ciclos. |
| `run` · `worker` · `scheduler` · `schedule tick` | Ejecutar el ciclo o procesar trabajos. |
| `db init` · `db migrate` · `db status` · `doctor` | Inicialización, migraciones y diagnóstico. |
| `user add` · `user reset-password` · `apikey create` | Gestionar usuarios y accesos de sistemas. |

Usa `--json` antes del comando para automatizar. El ciclo devuelve 0 al completarse, 1 ante un error general, 2 por argumentos o configuración y 3 en una ejecución parcial por defecto.

## API REST

Las personas acceden con sesión y envían `X-CSRF-Token` al modificar datos. Para sistemas crea una clave con `docker compose exec api bankbot apikey create erp --scope read`. Usa `write` solo si el sistema debe modificar datos. La API acepta `Authorization: Bearer` o `X-API-Key`.

| Método y ruta | Resultado |
| --- | --- |
| `POST /api/v1/statements` | Importación multipart con el campo `files`. Devuelve 201 y los resultados. |
| `GET /api/v1/transactions` · `GET /api/v1/balances` | Movimientos y continuidad de saldos. |
| `GET /api/v1/open-items` · `POST /api/v1/open-items` | Consulta y carga de partidas. |
| `POST /api/v1/match` · `GET /api/v1/matches` | Conciliación y consulta de propuestas. |
| `POST /api/v1/runs` · `GET /api/v1/jobs/{id}` | Solicitud de ciclo con respuesta 202 y consulta del trabajo por `job_id`. |
| `GET /api/v1/runs` · `GET /api/v1/reports/reconciliation?month=2026-10` | Resultado de negocio de los ciclos e informe Excel. |
| `GET /healthz` · `GET /readyz` | Estado del proceso y disponibilidad de SQL, esquema y cola. |

```bash
curl -fsS -H "Authorization: Bearer $BANKBOT_API_KEY" http://127.0.0.1:4318/api/v1/status
```

## Desarrollo y publicación

Python 3.13 y uv con [dependencias bloqueadas](uv.lock). La [guía de contribución](CONTRIBUTING.md) describe cómo ejecutar las pruebas contra SQL Server y Redis.

[GitHub Actions](.github/workflows/ci.yml) ejecuta Ruff, mypy, pytest en Linux, arranque de Compose, validación de VPS y Azure, análisis de la imagen con Trivy e inventario de componentes SPDX. Cada push validado a `main` publica en `ghcr.io/arcgabito/bank-bot` la imagen probada con etiquetas del SHA completo y `latest`. [Dependabot](.github/dependabot.yml) revisa semanalmente uv, Docker, Compose y Actions.

Consulta la [política de seguridad](SECURITY.md) para reportes privados y el [plan por fases](ROADMAP.md) para los hitos de operación y recuperación.

## Licencia

[MIT](LICENSE.md) · Copyright © 2026 ArcGabito.
