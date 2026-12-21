# BankBot

![Wallpaper](docs/WALLPAPER.png)

Bot RPA de **tesorería** para empresas peruanas: importa extractos bancarios (Excel/CSV de BCP, BBVA, Interbank, Scotiabank; ISO 20022 camt.053 y SWIFT MT940), los concilia contra cuentas por cobrar y por pagar, gestiona cobranzas y pagos con doble aprobación y proyecta el flujo de caja.

Stack: **Python 3.13 + uv · FastAPI · SQL Server / Azure SQL · Redis · colas (Dramatiq) · Docker**, desplegable en un VPS (Docker Compose) o en Azure Container Apps.

> **Estado**: en desarrollo. El plan por fases está en [ROADMAP.md](ROADMAP.md).

## Licencia

[MIT](LICENSE.md)
