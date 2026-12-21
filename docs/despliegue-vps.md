# BankBot en un VPS Linux

La [plantilla de VPS](../deploy/vps/compose.yaml) ejecuta Caddy, API, worker, programador y Redis en Linux amd64. Requiere una base SQL Server externa ya creada. El Compose de la raíz, con SQL Server Developer, queda reservado a desarrollo.

## Antes de arrancar

1. Prepara Docker Engine con Compose v2 o superior, un dominio que apunte al VPS y acceso entrante a 80 y 443 para Caddy. Restringe el acceso al equipo autorizado mediante la red o un control de acceso perimetral. La plantilla publica el inicio de sesión en el dominio configurado.
2. Configura SQL Server por una red protegida y con certificado válido para el nombre del servidor. Separa la cuenta de aplicación, con los permisos de lectura y escritura requeridos, de la de migración, con permisos para aplicar el esquema. Para actualizar una base con datos, comprueba que la segunda pueda crear y verificar el respaldo previo en el servidor SQL.
3. Obtén de la ejecución aprobada de [CI](https://github.com/ArcGabito/bank-bot/actions/workflows/ci.yml) el digest de la imagen. Autoriza la lectura de GHCR desde el VPS si el paquete es privado.
4. Desde la raíz del repositorio crea la configuración específica del VPS una sola vez.

```bash
cd deploy/vps
umask 077
test -e .env || cp .env.example .env
chmod 600 .env
```

Configura `BANKBOT_IMAGE=ghcr.io/arcgabito/bank-bot@sha256:<digest>`, el dominio sin protocolo, la base y ambos usuarios en el archivo protegido. Genera `REDIS_PASSWORD` con `openssl rand -hex 32`. Usa comillas simples en valores que contengan signos de dólar. Las credenciales de migración solo se inyectan en el servicio `migrate`. Retíralas del archivo tras cada migración y consérvalas en el gestor de secretos.

## Instalación y comprobación

Desde `deploy/vps`, con el archivo de entorno completo, ejecuta cada paso después de confirmar el éxito del anterior.

```bash
docker compose --profile tools config --quiet
docker compose --profile tools pull
docker compose run --rm migrate
docker compose up -d --wait --wait-timeout 240
docker compose exec api bankbot doctor
docker compose exec api bankbot user add tesoreria
docker compose ps
```

Crea el usuario una sola vez y guarda la contraseña generada en el gestor de secretos. Comprueba por HTTPS el inicio de sesión y `/readyz`. Verifica un ciclo con extractos ficticios y el reporte generado en `/data/exports`. Los procesos comparten el volumen `data` con UID 10001. Redis usa un volumen propio con AOF. Caddy mantiene los certificados en `caddy-data`.

## Actualización y recuperación

- Registra el digest actual y los resultados de la última restauración. Programa y verifica copias externas de la base y de los archivos persistentes. El ciclo de producción delega los respaldos al operador.
- Durante una ventana de mantenimiento detén el programador y el acceso a la API. Espera a que terminen los trabajos antes de detener el worker. Conserva los volúmenes y una copia consistente de SQL y archivos. Cambia el digest, repite la validación, descarga, migración y arranque.
- Ante un fallo detén las escrituras. Si la versión anterior admite el esquema nuevo, recupera su digest. En caso contrario restaura juntos base y archivos antes de iniciar la imagen anterior. Reconcilia trabajos pendientes y entregas externas antes de reactivar el programador.
- Antes del primer uso real ensaya la pérdida y recuperación del VPS, confirma el aislamiento por instalación y registra los tiempos y la pérdida de datos observada. CI valida la configuración y Caddy sin emitir certificados ni acceder a tu servidor.
