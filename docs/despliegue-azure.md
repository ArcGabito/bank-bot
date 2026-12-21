# BankBot en Azure Container Apps

La [plantilla Bicep](../deploy/azure/main.bicep) despliega la aplicación Linux en un entorno existente. La infraestructura compartida se prepara por separado. CI compila la plantilla sin conectarse a una suscripción. Ejecutar los comandos de despliegue en Azure puede generar costes.

## Requisitos de la instalación

- Un entorno de Container Apps con conectividad hacia Azure SQL, Key Vault, un Redis compatible con TLS y un registro ACR. Reserva un grupo de recursos por instalación. Elige la ubicación del entorno.
- Una carpeta SMB de [Azure Files registrada en el entorno](https://learn.microsoft.com/azure/container-apps/storage-mounts) con lectura y escritura. Usa su nombre de registro como `storageName`. El volumen se monta en `/data` para UID y GID 10001. Comprueba que los procesos puedan crear `inbox`, `inbox/partidas` y `exports`.
- Dos identidades administradas asignadas por el usuario en el grupo de recursos. Ambas necesitan [acceso de lectura a la imagen de ACR](https://learn.microsoft.com/azure/container-apps/managed-identity-image-pull). Regístralas como usuarios de la base Azure SQL. Concede a la identidad de migración los permisos de esquema y a la de ejecución los de operación. Verifica que la primera migración pueda crear tablas, índices y vistas.
- Un [secreto de Key Vault](https://learn.microsoft.com/azure/container-apps/manage-secrets) que contenga la URL completa `rediss://` con credenciales debidamente codificadas y la identidad de ejecución autorizada a leerlo. Usa una instancia dedicada a la instalación.
- [Importa en ACR](https://learn.microsoft.com/azure/container-registry/container-registry-import-images) la imagen publicada por CI desde GHCR usando su digest. Comprueba el digest en destino antes de activar una revisión.

## Despliegue en dos pasos

Prepara un archivo JSON de parámetros **fuera del repositorio** con los siguientes nombres. Las variables de shell `RG` y `PARAMS` representan el grupo y la ruta absoluta del archivo.

| Parámetro | Valor |
| --- | --- |
| `environmentId`, `location` | ID completo del entorno y región de Azure |
| `storageName` | Nombre del almacenamiento registrado en Container Apps |
| `registryServer`, `repositoryDigest` | Host de ACR sin protocolo y `bank-bot@sha256:<digest>` |
| `sqlServer`, `database` | Nombre DNS completo de Azure SQL y base existente |
| `runtimeIdentityName`, `migrationIdentityName` | Nombres de las dos identidades |
| `redisSecretUri` | URI HTTPS del secreto en Key Vault, sin incluir su valor |

Desde la raíz del repositorio usa Azure CLI en la suscripción prevista. En modo incremental, la primera operación prepara el [Job manual](https://learn.microsoft.com/azure/container-apps/jobs) de migración. Las revisiones existentes siguen activas. Para cambios incompatibles abre primero una ventana de mantenimiento, pausa el programador y detén las escrituras.

```bash
az deployment group create -g "$RG" --mode Incremental \
  --template-file deploy/azure/main.bicep --parameters "@$PARAMS" deployRuntime=false
az containerapp job start -g "$RG" -n bankbot-migrate
az containerapp job execution list -g "$RG" -n bankbot-migrate -o table
```

Comprueba que la ejecución recién iniciada terminó en `Succeeded`. Solo entonces aplica la misma versión con los procesos permanentes.

```bash
az deployment group create -g "$RG" --mode Incremental \
  --template-file deploy/azure/main.bicep --parameters "@$PARAMS" deployRuntime=true
az containerapp exec -g "$RG" -n bankbot-api --command "bankbot doctor"
```

En el primer arranque crea la cuenta con `bankbot user add tesoreria` desde una consola privada del contenedor. La API tiene ingreso interno, accesible desde el mismo entorno de Container Apps. Configura una puerta de entrada HTTPS autorizada antes del acceso de usuarios. El worker mantiene una réplica y el Job programado ejecuta `schedule tick` cada cinco minutos. El ciclo predeterminado vence cada media hora.

## Aceptación y recuperación

Valida el acceso a SQL por identidad, la lectura del secreto, la persistencia de archivos al cambiar de revisión y la ruta API → Redis → worker con datos ficticios. Ensaya la recuperación de Azure SQL y Azure Files. Si falla la activación, vuelve al digest anterior solo si el esquema es compatible. En otro caso recupera primero una copia consistente y revisa entregas pendientes. El escalado por cola y la validación operativa real siguen en el [plan](../ROADMAP.md).
