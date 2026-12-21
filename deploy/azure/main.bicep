@description('Entorno existente de Azure Container Apps con Azure Files registrado.')
param environmentId string
param location string = resourceGroup().location
param storageName string
param registryServer string
@description('Repositorio y digest en ACR, por ejemplo bank-bot@sha256:...')
param repositoryDigest string
param sqlServer string
param database string = 'bankbot'
param runtimeIdentityName string
param migrationIdentityName string
@description('URI de un secreto de Key Vault con la URL rediss:// de Redis.')
param redisSecretUri string
@description('Habilitar solo después de ejecutar correctamente bankbot-migrate.')
param deployRuntime bool = false

resource runtimeIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: runtimeIdentityName
}
resource migrationIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: migrationIdentityName
}

var image = '${registryServer}/${repositoryDigest}'
var sqlEnv = [
  { name: 'BANKBOT_DB_SERVER', value: sqlServer }
  { name: 'BANKBOT_DB_NAME', value: database }
  { name: 'BANKBOT_DB_AUTH', value: 'managed-identity' }
  { name: 'BANKBOT_DB_ENCRYPT', value: 'true' }
  { name: 'BANKBOT_DB_TRUST_CERT', value: 'false' }
  { name: 'BANKBOT_AUTO_MIGRATE', value: 'false' }
]
var runtimeEnv = concat(sqlEnv, [
  { name: 'BANKBOT_DB_MI_CLIENT_ID', value: runtimeIdentity.properties.clientId }
  { name: 'BANKBOT_SERVE_COOKIE_SECURE', value: 'true' }
  { name: 'BANKBOT_API_DOCS', value: 'false' }
  { name: 'BANKBOT_QUEUE_BACKEND', value: 'redis' }
  { name: 'BANKBOT_REDIS_URL', secretRef: 'redis-url' }
  { name: 'BANKBOT_SCHEDULE_CYCLE', value: '*/30 * * * *' }
  { name: 'BANKBOT_SCHEDULE_COLLECT', value: 'off' }
  { name: 'BANKBOT_SCHEDULE_INVOICEBOT', value: 'off' }
  { name: 'BANKBOT_SCHEDULE_MATCH', value: 'off' }
  { name: 'BANKBOT_SCHEDULE_REPORT', value: 'off' }
  { name: 'BANKBOT_SCHEDULE_BACKUP', value: 'off' }
  { name: 'BANKBOT_RUN_BACKUP', value: 'false' }
])
var runtimeAccess = {
  type: 'UserAssigned'
  userAssignedIdentities: {
    '${runtimeIdentity.id}': {}
  }
}
var runtimeConfig = {
  registries: [
    { server: registryServer, identity: runtimeIdentity.id }
  ]
  secrets: [
    { name: 'redis-url', keyVaultUrl: redisSecretUri, identity: runtimeIdentity.id }
  ]
}
var volumes = [
  {
    name: 'data'
    storageType: 'AzureFile'
    storageName: storageName
    mountOptions: 'uid=10001,gid=10001,dir_mode=0770,file_mode=0660,mfsymlinks,nobrl'
  }
]
var runtimeContainer = {
  image: image
  env: runtimeEnv
  resources: { cpu: json('0.5'), memory: '1Gi' }
  volumeMounts: [
    { volumeName: 'data', mountPath: '/data' }
  ]
}

resource migrate 'Microsoft.App/jobs@2024-03-01' = {
  name: 'bankbot-migrate'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${migrationIdentity.id}': {}
    }
  }
  properties: {
    environmentId: environmentId
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      registries: [
        { server: registryServer, identity: migrationIdentity.id }
      ]
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: image
          args: ['db', 'migrate']
          env: concat(sqlEnv, [
            { name: 'BANKBOT_DB_MI_CLIENT_ID', value: migrationIdentity.properties.clientId }
          ])
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
    }
  }
}

resource api 'Microsoft.App/containerApps@2024-03-01' = if (deployRuntime) {
  name: 'bankbot-api'
  location: location
  identity: runtimeAccess
  properties: {
    managedEnvironmentId: environmentId
    configuration: union(runtimeConfig, {
      activeRevisionsMode: 'Single'
      ingress: { external: false, allowInsecure: false, targetPort: 8000, transport: 'auto' }
    })
    template: {
      volumes: volumes
      containers: [
        union(runtimeContainer, {
          name: 'api'
          args: ['serve']
          probes: [
            { type: 'Readiness', httpGet: { path: '/readyz', port: 8000 }, periodSeconds: 15, timeoutSeconds: 5 }
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 30, timeoutSeconds: 5 }
          ]
        })
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource worker 'Microsoft.App/containerApps@2024-03-01' = if (deployRuntime) {
  name: 'bankbot-worker'
  location: location
  identity: runtimeAccess
  properties: {
    managedEnvironmentId: environmentId
    configuration: union(runtimeConfig, { activeRevisionsMode: 'Single' })
    template: {
      volumes: volumes
      containers: [
        union(runtimeContainer, {
          name: 'worker'
          args: ['worker', '--queues', 'ingest,match,default']
        })
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource scheduler 'Microsoft.App/jobs@2024-03-01' = if (deployRuntime) {
  name: 'bankbot-scheduler'
  location: location
  identity: runtimeAccess
  properties: {
    environmentId: environmentId
    configuration: union(runtimeConfig, {
      triggerType: 'Schedule'
      replicaTimeout: 240
      replicaRetryLimit: 1
      scheduleTriggerConfig: { cronExpression: '*/5 * * * *', parallelism: 1, replicaCompletionCount: 1 }
    })
    template: {
      containers: [
        union(runtimeContainer, { name: 'scheduler', args: ['schedule', 'tick'] })
      ]
      volumes: volumes
    }
  }
}
