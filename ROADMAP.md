# BankBot · Plan de tesorería empresarial

**Objetivo.** Automatizar la tesorería de varias empresas peruanas desde la recepción del extracto hasta el cierre mensual. Cada movimiento debe poder rastrearse hasta su archivo original, las partidas afectadas, la regla aplicada, las personas que intervinieron y la confirmación del sistema de destino.

**Primer hito.** Un operador carga un extracto en la web, sigue el trabajo, resuelve las diferencias y descarga el reporte. Si se reinicia el worker o se repite la carga, el saldo y el número de movimientos se mantienen. El primer piloto funciona en modo de consulta y conciliación, con el envío de pagos desactivado.

## Referencia y diagnóstico inicial

Comparación del 21 de diciembre de 2026 con [InvoiceBot en `main`, revisión `9e7f30c`](https://github.com/ArcGabito/invoice-bot/tree/9e7f30cabe13e64794fb18ab591738469c173256). La referencia es la implementación Python de esa revisión. Los enlaces fijan el código consultado con `gh` para poder repetir la comparación.

| Capacidad de InvoiceBot | Situación en BankBot | Trabajo prioritario |
| --- | --- | --- |
| [Capas, contexto y CLI](https://github.com/ArcGabito/invoice-bot/tree/9e7f30cabe13e64794fb18ab591738469c173256/src/invoicebot) | Existen `domain`, `application`, `infrastructure`, FastAPI, Typer, Python 3.13 y `uv.lock`. [Service](src/bankbot/application/service.py) agrupa varios casos de uso y el cliente HTTP. | Separar casos de uso y adaptadores sin cambiar los comandos públicos. |
| [Registro de tareas](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/src/invoicebot/application/tasks.py) y ejecución distribuida | [M002](src/bankbot/infrastructure/db/migrations.py) ya crea `jobs`, `schedules`, `outbox_events`, `webhooks` y `webhook_deliveries`. Hay código de Redis, Dramatiq y cron. [AppContext](src/bankbot/context.py) importa `application.tasks`, que falta. | Conectar tareas, comandos y API. `POST /statements` procesa en línea y `POST /runs` crea un hilo local. |
| [Administración](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/docs/administracion.md) y [aislamiento por empresa](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/docs/seguridad-y-empresas.md) | Hay revisión web, usuarios, sesiones, claves y un adaptador OIDC. Faltan `application.companies` y `AppContext.companies`, que usa [add_webhook](src/bankbot/application/integrations.py). | Completar empresas, cuentas, permisos, políticas SQL y panel de administración. |
| [Cuentas por pagar](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/docs/cuentas-por-pagar.md) | `InvoiceBotClient` consume un CSV mensual de `/api/v1/exports`. [El motor](src/bankbot/domain/matching.py) ya propone pagos agrupados y parciales por referencia. | Incorporar saldos pendientes y confirmación por API. Probar concurrencia, diferencias y reversos. |
| [Imagen y procesos](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/docker-compose.yml), [CI](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/.github/workflows/ci.yml) y [operación](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/docs/operacion.md) | Hay Caddyfile, copias SQL y telemetría parcial. Faltan imagen, Compose, workflows, Bicep y Helm. | Probar primero la instalación y recuperación en Linux local. Validar cada destino por separado. |

**Línea base local.** Pasaron 16 pruebas unitarias y 4 de integración con SQL Server 2022, además de Ruff y formato. `mypy` detectó el acceso a `ctx.companies`. La suite actual no ejecuta un worker de Redis. Los hitos siguientes se marcan al reunir la evidencia de aceptación.

### Avance de la plataforma

El primer entorno local ya incorpora imagen Linux, Compose, SQL Server, Redis, registro de tareas, worker y programador. La API encola los ciclos y permite consultar su estado. Hay pruebas de integración con un worker real. Los webhooks que especifican empresa se rechazan hasta implementar el aislamiento. Consulta el [README](README.md) para la instalación y el [workflow](.github/workflows/ci.yml) para las validaciones. La tabla anterior describe el punto de partida previo a estos cambios.

## Arquitectura objetivo

Una aplicación modular, una imagen Linux amd64 versionada y varios procesos independientes. Los destinos prioritarios son VPS Linux y Azure Container Apps. Cada bot conserva su propia base, credenciales y ciclo de despliegue. Las integraciones se hacen por API y eventos.

```text
Operador / ERP / email-bot ── HTTPS ──► FastAPI   /admin  /  /api/v1
                                          │
Carpeta / SFTP ◄── worker de ingesta      │      scheduler o schedule tick
                       │                  ▼                │
                       └──────► /data + SQL Server ◄───────┘
                                archivos   │ jobs, negocio, auditoría, outbox
                                          ▼
                                  Redis + Dramatiq
                                solo identificadores
                                          │
                        ┌─────────────────┼─────────────────┐
                        ▼                 ▼                 ▼
                  ingest, default       match          payments
                  E/S y avisos       conciliación    lotes autorizados
                        └─────────────────┼─────────────────┘
                                          ▼
                              SQL + entregas pendientes
                                          │
                               InvoiceBot / ERP / email-bot
```

### Responsabilidades del código

| Ubicación | Responsabilidad y límite |
| --- | --- |
| `domain/` | Dinero en céntimos y moneda ISO, identidad del movimiento, asignaciones, conciliación, autorizaciones y cierre. Reglas puras con pruebas deterministas. |
| `application/` | Casos de uso de importación, revisión, pagos, programación y reportes. Declarar en `ports.py` los contratos de bancos, archivos, ERP, tipos de cambio y avisos. Registrar cada tarea en `tasks.py`. |
| `infrastructure/` | SQLAlchemy y ODBC 18, migraciones, lectores de archivos, Redis, HTTP, SFTP, OIDC, telemetría e informes. Un adaptador por formato o proveedor. |
| `api/` y `cli.py` | Validar la entrada y los permisos. La web, la API, la CLI y los workers invocan los mismos casos de uso. |
| `context.py` y `config.py` | Construir dependencias por proceso, validar `BANKBOT_*`, gestionar sesiones y cerrar recursos. Mantener los secretos fuera de logs, argumentos y mensajes. |

### Procesos y garantías de ejecución

| Comando objetivo | Función | Despliegue |
| --- | --- | --- |
| `bankbot db migrate` | Migraciones versionadas bajo bloqueo antes de activar la versión | Tarea única por despliegue |
| `bankbot serve` | API y web sin estado local de negocio | Réplicas detrás de HTTPS |
| `bankbot worker --queues ingest,default` | Importación, sincronización, reportes, webhooks y mantenimiento | Escalable según antigüedad y profundidad de cola |
| `bankbot worker --queues match` | Conciliación intensiva, equivalente al proceso especializado de InvoiceBot | Escalado independiente, exclusión por empresa y cuenta |
| `bankbot worker --queues payments` | Preparación y exportación de lotes en la fase 5 | Identidad separada, permisos mínimos y exclusión por lote |
| `bankbot scheduler` o `bankbot schedule tick` | Evaluar cron, recuperar trabajos pendientes y reintentar entregas | Servicio continuo o tarea programada, con el candado SQL de [scheduler.py](src/bankbot/application/scheduler.py) |
| `bankbot run` | Ciclo local y pruebas en Linux | `BANKBOT_QUEUE_BACKEND=inline` sin dependencia de Redis |

- **Persistencia.** Guardar el archivo en almacenamiento compartido con huella y permisos por empresa. Registrar en SQL su referencia y el trabajo antes de publicar su ID. Detectar archivos huérfanos y trabajos sin publicar al recuperar el servicio.
- **Reintentos.** Asumir entrega al menos una vez. Usar claves únicas por empresa, operación y referencia, transacciones y control de concurrencia. Registrar intento, error, próxima ejecución y resultado. Separar fallos transitorios de archivos inválidos.
- **Eventos.** Escribir el cambio, la auditoría y el evento en la misma transacción SQL. Despachar después del commit, firmar CloudEvents con HMAC-SHA256 y deduplicar por emisor y evento. Conservar entregas fallidas para revisión y reenvío.
- **Contabilidad.** La suma aplicada y las diferencias justificadas deben cuadrar con el movimiento. Impedir sobreaplicaciones, cruces entre empresas y cambios en periodos cerrados. Corregir con reversos vinculados a la operación original.

## Plan de ejecución

### Fase 0 · Completar la plataforma y el primer ciclo distribuido

- [ ] **0.1 · Arranque reproducible.** Documentar desarrollo, CLI, API y formato de partidas en README, `.env.example`, `CHANGELOG.md` y `docs/`. Completar el acceso a empresas para webhooks con una migración incremental y pruebas de RUC desconocido. Conservar M001 y M002 para instalaciones existentes.
- [ ] **0.2 · Tareas.** Crear el registro para `bot.cycle`, `inbox.collect`, `statements.import`, `invoicebot.sync`, `matching.run`, `reports.reconciliation`, `db.backup`, `jobs.purge`, `webhooks.sweep` y `webhooks.deliver`. Exponer `worker`, `scheduler`, `schedule tick`, `jobs` y `tasks` en Typer. Probar que toda programación apunta a una tarea registrada.
- [ ] **0.3 · API.** Reemplazar el hilo local de ciclos por trabajos persistidos. Con Redis, `POST /api/v1/statements` y `POST /api/v1/runs` devuelven `202` y `job_id`. Conservar el `201` y el resumen de importación en modo inline. Aceptar `Idempotency-Key`, devolver el resultado previo y rechazar con `409` una clave reutilizada con otro contenido.
- [ ] **0.4 · Operación.** Incorporar `/api/v1/tasks`, `/jobs`, `/jobs/{id}`, progreso SSE, reintento, cancelación y `/schedules` bajo el mismo prefijo. Mantener `/healthz`, ampliar `/readyz` a SQL, esquema, almacenamiento y Redis cuando corresponda. Proteger `/metrics`.
- [x] **0.5 · Linux y CI.** Dockerfile multietapa con uv fijado, ODBC 18 y usuario sin privilegios. Compose con migración, API, worker, scheduler, Redis persistente, volumen `/data` y SQL Server. GitHub Actions con `uv sync --locked`, Ruff, formato, mypy, pytest, SQL Server 2022, Redis 8 y prueba de la imagen.
- [x] **0.6 · Plantillas Linux.** Separar el [Compose para VPS](docs/despliegue-vps.md) con Caddy y SQL Server externo del entorno local. Compilar la [plantilla de Azure Container Apps](docs/despliegue-azure.md) y comprobar ambos destinos en CI.
- [ ] **0.7 · Ensayo en destino.** Verificar certificados, red privada, permisos, persistencia, migración y recuperación en cada entorno antes del piloto.

**Aceptación.** Instalar desde cero y actualizar desde M002. Enviar dos veces el mismo archivo mientras Redis se interrumpe, recuperar el servicio y reiniciar un worker durante la ejecución. Verificar un solo efecto, historial consultable y el mismo reporte que en modo inline. Ejecutar dos ticks simultáneos y comprobar una sola ejecución por vencimiento.

### Fase 1 · Administración, multiempresa y control de acceso

- [ ] Incorporar `bank_accounts` y pertenencia a empresas en extractos, movimientos, partidas, asignaciones, trabajos, suscripciones, auditoría y reportes. Migrar datos históricos con un mapa de cuentas validado. Bloquear registros ambiguos hasta que un administrador los asigne.
- [ ] Implementar `/admin` según la [guía de diseño del panel](DESIGN.md#administración-del-bot), con alta inicial mediante token de un solo uso, usuarios, empresas, cuentas, permisos, claves, conexiones, calendarios, trabajos y diagnóstico. Conectar OIDC para Microsoft y Google. Aplicar CSRF y límites de peticiones.
- [ ] Definir permisos por empresa y cuenta para tesorería, aprobador, contabilidad, cobranzas, auditor y administrador. Aplicar Row-Level Security de SQL Server y limpiar el contexto al reutilizar conexiones. Restringir claves de servicio por capacidad y empresa.
- [ ] Cifrar cuentas y CCI, enmascarar pantallas, exportaciones y logs según permisos y auditar cambios con actor, motivo y valores protegidos. Exigir un segundo responsable para cambios de beneficiarios y conciliaciones manuales sensibles.

**Aceptación.** Ejecutar una matriz de permisos con dos empresas y cuentas de igual numeración. Probar API, descargas, eventos, SQL, workers y conexiones reutilizadas. Demostrar que cada actor solo accede a su ámbito y que el alta inicial queda cerrada.

### Fase 2 · Ingesta desatendida e integración con InvoiceBot

- [ ] Mantener Excel, CSV, camt.053 y MT940. Ampliar las muestras ficticias por banco y versión para BCP, BBVA, Interbank, Scotiabank, BanBif y cajas. Incorporar camt.052, carpeta compartida, carga web, SFTP y recepción desde email-bot.
- [ ] Registrar origen, empresa, cuenta, moneda, fecha bancaria, huella, conteos y saldos. Poner en cuarentena formatos desconocidos, archivos incompletos y cuentas sin asignar. Alertar sobre discontinuidades y extractos ausentes según el calendario pactado por cuenta.
- [ ] Sincronizar partidas desde ERP e InvoiceBot con trazabilidad hasta el documento original. Mantener el CSV para cargas históricas. Separar neto, retención y detracción, y registrar la fuente y fecha de cada tipo de cambio.
- [ ] Implementar primero la lectura del contrato siguiente. Habilitar la escritura tras validar la conciliación de la fase 3 y los controles de la fase 5.

#### Contrato entre los dos bots

La [API de InvoiceBot](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/src/invoicebot/api/app.py) y su [lógica de pagos](https://github.com/ArcGabito/invoice-bot/blob/9e7f30cabe13e64794fb18ab591738469c173256/src/invoicebot/application/payables.py) fijan el contrato de referencia. InvoiceBot administra la obligación y su saldo. BankBot conserva la evidencia bancaria y las asignaciones.

| Paso | Interfaz | Comportamiento de BankBot |
| --- | --- | --- |
| 1. Alta | InvoiceBot emite `invoice.payment_scheduled` | Verificar firma, antigüedad, emisor y empresa. Guardar la recepción antes de responder. Actualizar una partida por conexión, empresa e `invoice_id`. |
| 2. Recuperación | `GET /api/v1/payables?status=scheduled` y `?status=partial` | Consultar ambos estados. El valor predeterminado solo incluye programadas. Usar `pending_cents`, moneda y vencimiento. Investigar discrepancias y consultar el estado final antes de cerrar una partida ausente. |
| 3. Conciliación | Cargo bancario confirmado | Vincular movimiento e importe aplicado a cada factura. Validar empresa, moneda y saldo. Registrar la entrega pendiente junto con el cambio. |
| 4. Confirmación | `POST /api/v1/payments` con permiso `payments:write` | Enviar `invoice_id`, `amount` decimal en moneda del comprobante, `paid_on` y `reference` estable de hasta 60 caracteres por aplicación. Reutilizar la referencia si se pierde la respuesta. |
| 5. Verificación | InvoiceBot devuelve `partial` o `paid` y emite `invoice.paid` | Guardar el acuse, comparar saldos y distinguir pagos parciales de liquidaciones. Publicar `payment.confirmed` de BankBot para otros consumidores. Coordinar un único aviso al proveedor. |

**Aceptación.** Simular un evento duplicado, uno perdido y otro fuera de orden. Una obligación de S/ 1 000 con S/ 400 ya pagados debe importar S/ 600 pendientes. Repetir la sincronización conserva ese saldo. La recepción de un extracto por dos canales conserva movimientos gemelos legítimos y elimina duplicados de la misma operación.

### Fase 3 · Conciliación explicable y contabilidad

- [ ] Ampliar las reglas actuales a varias transferencias por partida, relaciones N a N, anticipos, devoluciones, pagos agrupados y diferencias justificadas por comisión, redondeo o tipo de cambio. Conciliar detracciones en la cuenta del Banco de la Nación.
- [ ] Guardar regla, versión, confianza, evidencia y motivo de excepción. Configurar umbrales por empresa y simular nuevas reglas contra un mes cerrado antes de activarlas. Mantener la memoria de rechazos y las asociaciones de contrapartes revisadas.
- [ ] Ofrecer una bandeja para ambigüedades, ajustes y reversos. Una sugerencia opcional de IA sobre una glosa requiere revisión humana. Mantener las decisiones financieras en reglas auditables y autorizaciones explícitas.
- [ ] Generar asientos balanceados para cobros, pagos, comisiones, ITF y diferencia de cambio. Exportar CSV, Excel, Concar, Siscont y adaptadores para Vortex ERP u Odoo con identificadores de lote reproducibles.

**Aceptación.** Comparar un mes anonimizado con un cierre validado por contabilidad. Medir aciertos, falsos positivos, cobertura automática y excepciones por regla. Dos workers que compitan por la misma partida deben respetar su saldo. Un reverso debe restaurar los importes y conservar la historia.

### Fase 4 · Cobranzas

- [ ] Calcular antigüedad por cliente y moneda, DSO, vencimientos, promesas de pago, disputas y recaudación por código de cliente. Gestionar una bandeja de abonos sin identificar y solicitudes de sustento.
- [ ] Programar recordatorios con email-bot por empresa, con estado de cuenta y calendario configurable. Como punto de partida, usar los días −3, 0, 7, 15 y 30 respecto del vencimiento. Consultar el saldo justo antes de enviar y suspender avisos por disputa o pago total.
- [ ] Publicar `receivable.collected` y proponer `receivable.overdue` para email-bot. Enviar sugerencias de bloqueo de crédito al ERP para revisión.

**Aceptación.** Simular el calendario completo, un pago parcial, una promesa incumplida y una liquidación mientras el aviso está en cola. Comprobar un aviso por etapa, el importe pendiente correcto y ningún envío tras la liquidación.

### Fase 5 · Pagos con segregación de funciones

- [ ] Crear propuestas por empresa, vencimiento, prioridad, saldo disponible y moneda. Validar cuenta de destino, cambios recientes, límites y duplicados. Separar preparación y aprobación, con dos aprobadores distintos del preparador. Invalidar las firmas si cambia el contenido del lote.
- [ ] Implementar la cola `payments` en el registro, worker y despliegues. Versionar adaptadores para proveedores, haberes, CTS y detracciones por banco. Conservar la huella del archivo aprobado y auditar cada descarga.
- [ ] Distinguir preparado, aprobado, exportado, enviado, aceptado, rechazado, incierto y conciliado. Iniciar con carga manual en la banca. Habilitar envío host-to-host por banco solo después de homologar archivos, acuses y recuperación. Ante respuesta incierta, consultar el estado y bloquear el reenvío automático.
- [ ] Ejecutar los pasos 3 a 5 del contrato al confirmar el cargo. Tratar devoluciones y anulaciones posteriores como excepciones con aprobación y ajuste coordinado. Acordar el contrato de reverso con InvoiceBot antes de automatizarlo.

**Aceptación.** En un entorno de pruebas, rechazar la autoaprobación, el cambio de cuenta tras la firma y un segundo envío del mismo lote. Simular un timeout después de que InvoiceBot registre el pago, reintentar con la misma referencia y verificar una sola aplicación. Probar pagos parciales, rechazos y devoluciones.

### Fase 6 · Caja y cierre mensual

- [ ] Consolidar posición diaria por empresa, banco y moneda. Proyectar 13 semanas con cobros, pagos, planilla, impuestos, recurrentes y fondos restringidos. Comparar pronóstico y resultado. Emitir `cash.low_balance` con umbrales configurables y avisos por correo, Teams o Slack.
- [ ] Conciliar banco y libros, documentar diferencias y firmar el cierre por cuenta y periodo. Bloquear ediciones y exigir reapertura autorizada con motivo. Generar un paquete de auditoría PDF y Excel con saldos, partidas, adjuntos referenciados e historial.
- [ ] Publicar vistas de lectura para Power BI con segregación por empresa. Medir conciliación automática, DSO, días de caja, cobros y pagos semanales y desviación de la proyección.

**Aceptación.** Reconstruir un cierre a partir de la evidencia almacenada y comparar los saldos por moneda con el mayor contable. Una importación tardía debe abrir una excepción y conservar intacto el cierre firmado.

### Fase 7 · Despliegue empresarial y continuidad

La preparación operativa comienza en la fase 0. La validación de recuperación, alertas y acceso del destino elegido precede al uso de datos reales o a la habilitación de envíos bancarios.

| Destino | Entregables | Evidencia de aceptación |
| --- | --- | --- |
| VPS Linux | Compose, Caddy, Redis con AOF y política `noeviction`, SQL Server local o externo y volúmenes persistentes | Instalar, migrar, actualizar y recuperar una versión anterior con base y archivos coherentes. |
| Azure Container Apps | Bicep, Azure SQL, identidad administrada, Key Vault, Azure Files, Redis administrado, workers con KEDA y jobs de migración y cron | Compilar Bicep en CI. En una instalación de prueba, validar identidad, conectividad, escalado y reversión de revisión. |
| Kubernetes (opcional, posterior a VPS y Azure) | Chart Helm para API, workers, programador y migración con SQL y Redis externos y volumen compartido | Ejecutar `helm lint` y `helm template`. Probar instalación, actualización gradual y recuperación en un clúster de prueba. |

- [ ] Publicar una imagen de GHCR identificada por digest con SBOM, Trivy y Dependabot. Validar Compose, Bicep y Helm en CI. Configurar despliegue de Azure mediante OIDC y separar credenciales de migración, aplicación y pagos.
- [ ] Correlacionar solicitudes, trabajos, ciclos y entregas con OpenTelemetry. Añadir métricas Prometheus y alertas de cola detenida, trabajos fallidos, extractos faltantes, descuadres y pagos sin acuse. Evitar datos bancarios en métricas y trazas.
- [ ] Documentar responsables de incidentes, rotación de claves, revisión periódica de accesos, retención y restauración. Evaluar los controles frente a OWASP ASVS nivel 2 y guardar la evidencia de las aprobaciones en un registro protegido contra alteraciones.
- [ ] Acordar objetivos de disponibilidad, pérdida máxima de datos (RPO) y tiempo de recuperación (RTO) con cada instalación. Ensayar caída de Redis, pérdida de worker, restauración SQL y recuperación de archivos. Probar varias réplicas de API y redundancia de datos según el destino.
- [ ] Ejecutar carga con datos sintéticos, empezando por 100 000 movimientos mensuales por empresa. Registrar volumen, concurrencia, latencia p95, antigüedad de la cola, tasa de errores y tiempo de conciliación. Establecer límites de aceptación medidos antes de ampliar el piloto.

**Aceptación.** Adjuntar por destino la versión de imagen, el informe de carga, el resultado del ensayo de restauración y los tiempos observados frente al RPO y RTO acordados. La validación de plantillas en CI cubre la configuración. La validación operativa requiere una instalación probada.

## Orden de entrega y decisión de salida

| Entrega | Dependencias | Evidencia para autorizar el siguiente paso |
| --- | --- | --- |
| Primera demostración local | 0.1 a 0.5 | CI verde y ciclo completo en Compose con datos ficticios, tanto en modo inline como con Redis. |
| Piloto de conciliación | Fases 1 a 3 y controles operativos del destino | Dos empresas aisladas, saldos contrastados con contabilidad, alertas activas y restauración probada. |
| Cobranzas y pagos | Ambas parten de la fase 3 y pueden avanzar por separado | Calendario simulado para avisos. Para pagos, aprobación independiente, homologación del banco y prueba de duplicados con InvoiceBot. |
| Cierre y expansión | Fase 6 y validación de fase 7 por destino | Cierre reproducible, revisión de accesos y recuperación dentro de los objetivos acordados. |

Cada entrega debe incluir pruebas automatizadas, guía de operación y, si cambia datos persistidos, migración incremental y procedimiento de recuperación. Usar muestras ficticias en el repositorio y conservar la evidencia sensible en el entorno autorizado de cada empresa.
