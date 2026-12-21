# Seguridad de BankBot

**[Enviar un reporte privado en GitHub](https://github.com/ArcGabito/bank-bot/security/advisories/new)**

Usa este canal para comunicar accesos indebidos, exposición de credenciales, alteración de saldos, fallos de autorización o problemas al procesar archivos. Mantén los detalles fuera de issues, PR y registros públicos. Para errores funcionales sigue [CONTRIBUTING.md](CONTRIBUTING.md).

## Información útil

- Indica el commit, etiqueta o digest de la imagen, entorno y componentes afectados.
- Describe los permisos necesarios, los pasos mínimos en una instalación de prueba autorizada, el resultado esperado y el impacto observado.
- Adjunta solo ejemplos ficticios o evidencia depurada. Excluye extractos originales, nombres, RUC, números de cuenta, CCI, contraseñas, cookies, cabeceras de autorización, archivos de entorno y respaldos.
- Si aparecen datos ajenos, detén la prueba y comunica la observación por el canal privado.

## Seguimiento

La referencia de mantenimiento es [main](https://github.com/ArcGabito/bank-bot/tree/main). Conserva el digest de la versión desplegada para poder identificarla. El proyecto aún no ha definido un calendario de soporte de versiones anteriores. Coordina la divulgación con los mantenedores y consulta los [avisos publicados](https://github.com/ArcGabito/bank-bot/security/advisories).

## Operación local

El Compose de la raíz está destinado a desarrollo con datos ficticios. Mantén el acceso en localhost. El modelo actual comparte la base entre los usuarios de cada instalación y todavía carece de aislamiento multiempresa. Las plantillas de [VPS Linux](docs/despliegue-vps.md) y [Azure Container Apps](docs/despliegue-azure.md) separan la migración del servicio. Antes de operar revisa los controles pendientes del [plan](ROADMAP.md), incluido el acceso por empresa, la gestión de secretos y la restauración de copias.

Si una credencial se expone, revócala en su origen, actualiza los procesos afectados y revisa el historial de acceso. Conserva las evidencias en un lugar restringido y avisa al responsable de la instalación.
