# Contribuir a BankBot

Trabaja con datos ficticios. Para incidentes de seguridad usa el [canal privado](SECURITY.md). Las incidencias públicas sirven para propuestas y errores funcionales reproducibles sin información bancaria.

## Preparar el entorno

Clona el repositorio y crea una rama desde la última versión de `main`.

```bash
git clone https://github.com/ArcGabito/bank-bot.git
cd bank-bot
git switch -c feat/mi-cambio
uv sync --locked
```

La aplicación se entrega en contenedores Linux amd64 para VPS y Azure Container Apps. Se usa Python 3.13. En Linux instala el gestor unixODBC y el controlador Microsoft ODBC 18 para SQL Server. Para probar el sistema completo con Docker sigue el [inicio rápido](README.md#inicio-rápido). Los puertos de SQL Server y Redis quedan en la red interna de Compose.

## Comprobar los cambios

Para cambios en la interfaz, sigue la [guía de diseño de BankBot](DESIGN.md). Comprueba el foco con teclado, la lectura de importes y los estados de carga, error y lista vacía en los [tamaños de pantalla de referencia](DESIGN.md#comprobación-visual).

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest tests/unit
```

Cuando modifiques los despliegues, ejecuta `scripts/check-deploy.sh` con Docker Compose y Bicep o Azure CLI instalados. El control `cloud` valida el Compose de VPS, Caddy y la compilación de Bicep sin crear recursos.

Para integración usa un SQL Server **exclusivo de pruebas** con permisos de creación y eliminación de bases. Configura las variables siguientes en tu terminal. Los valores de conexión SQL también pueden ir en `.env.test`, ignorado por Git.

| Variable | Uso |
| --- | --- |
| `BANKBOT_TEST_DB_SERVER`, `BANKBOT_TEST_DB_PORT` | Servidor y puerto del entorno de prueba |
| `BANKBOT_TEST_DB_USER`, `BANKBOT_TEST_DB_PASSWORD` | Credenciales de prueba para SQL Server |
| `BANKBOT_TEST_DB_TRUST_CERT` | Solo para una instancia local con certificado autofirmado |
| `BANKBOT_TEST_REDIS_URL` | URL de Redis de pruebas, por ejemplo `redis://127.0.0.1:6379/15`. Expórtala en la terminal. |

```bash
export BANKBOT_TEST_DB_REQUIRED=true BANKBOT_TEST_REDIS_REQUIRED=true
uv run pytest --cov --cov-report=term-missing:skip-covered
```

Pytest crea y elimina una base con nombre aleatorio y usa un espacio de claves de Redis propio. Sin las conexiones, las pruebas correspondientes se omiten salvo que se hayan marcado obligatorias. En CI ambas son obligatorias.

## Preparar el PR

1. Mantén las reglas financieras en `domain`, los casos de uso en `application` y los adaptadores en `infrastructure`. Trabaja en céntimos y distingue las monedas.
2. Añade una prueba reproducible del cambio. En importaciones comprueba duplicados y en conciliaciones comprueba saldos y reversos. Para cambios de esquema crea una migración incremental y documenta la recuperación.
3. Si cambias dependencias, actualiza `pyproject.toml` y `uv.lock` juntos con uv. Revisa `git diff --cached` y excluye credenciales, extractos, informes y copias.
4. Abre un PR hacia `main` con el problema, la solución, las pruebas y el impacto operativo. Actualiza la rama, resuelve las conversaciones y espera los controles `lint`, `test`, `cloud` y `docker`. Usa squash o rebase para mantener el historial lineal.

Las contribuciones se distribuyen bajo la [licencia MIT](LICENSE.md).
