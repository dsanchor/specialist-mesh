targetScope = 'resourceGroup'

type deploymentType = {
  name: string
  model: {
    format: string
    name: string
    version: string
  }
  sku: {
    name: string
    capacity: int
  }
}

param location string = resourceGroup().location
param foundryAccountName string
param foundryProjectName string
param generativeDeploymentName string
param decisionDeploymentName string
@minValue(1)
param decisionDeploymentCapacity int = 10
param tags object = {}

var deployments deploymentType[] = [
  {
    name: generativeDeploymentName
    model: {
      format: 'OpenAI'
      name: 'gpt-6-luna'
      version: '2026-09-22'
    }
    sku: {
      name: 'GlobalStandard'
      capacity: 10
    }
  }
  {
    name: decisionDeploymentName
    model: {
      format: 'Microsoft'
      name: 'Microsoft-Decision-1.1'
      version: '1'
    }
    sku: {
      name: 'GlobalStandard'
      capacity: decisionDeploymentCapacity
    }
  }
]

var logAnalyticsWorkspaceName = '${foundryAccountName}-logs'
var applicationInsightsName = '${foundryAccountName}-insights'
var applicationInsightsConnectionName = '${foundryProjectName}-appinsights'

resource logAnalyticsWorkspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: logAnalyticsWorkspaceName
  location: location
  tags: tags
  properties: {
    retentionInDays: 30
    sku: {
      name: 'PerGB2018'
    }
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource applicationInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: applicationInsightsName
  location: location
  kind: 'web'
  tags: tags
  properties: {
    Application_Type: 'web'
    Flow_Type: 'Bluefield'
    Request_Source: 'rest'
    WorkspaceResourceId: logAnalyticsWorkspace.id
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: false
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource account 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: foundryAccountName
  location: location
  tags: tags
  sku: {
    name: 'S0'
  }
  kind: 'AIServices'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    allowProjectManagement: true
    customSubDomainName: foundryAccountName
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: true
  }

  @batchSize(1)
  resource modelDeployments 'deployments' = [
    for deployment in deployments: {
      name: deployment.name
      properties: {
        model: deployment.model
      }
      sku: deployment.sku
    }
  ]

  resource project 'projects' = {
    name: foundryProjectName
    location: location
    identity: {
      type: 'SystemAssigned'
    }
    properties: {
      description: '${foundryProjectName} Project'
      displayName: foundryProjectName
    }
    dependsOn: [
      modelDeployments
    ]

    resource appInsightsConnection 'connections' = {
      name: applicationInsightsConnectionName
      properties: {
        category: 'AppInsights'
        target: applicationInsights.id
        authType: 'ApiKey'
        isSharedToAll: true
        credentials: {
          key: applicationInsights.properties.ConnectionString
        }
        metadata: {
          ApiType: 'Azure'
          ResourceId: applicationInsights.id
        }
      }
    }
  }
}

resource projectApplicationInsightsReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(applicationInsights.id, account::project.id, 'Reader')
  scope: applicationInsights
  properties: {
    principalId: account::project.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      'acdd72a7-3385-48ef-bd42-f606fba81ae7'
    )
  }
}

output AZURE_RESOURCE_GROUP string = resourceGroup().name
output AZURE_AI_ACCOUNT_NAME string = account.name
output AZURE_AI_PROJECT_NAME string = foundryProjectName
output AZURE_AI_PROJECT_ID string = account::project.id
output FOUNDRY_PROJECT_ENDPOINT string = 'https://${account.name}.services.ai.azure.com/api/projects/${foundryProjectName}'
output AZURE_FOUNDRY_RESOURCE_ENDPOINT string = 'https://${account.name}.services.ai.azure.com'
output AZURE_AI_PROJECT_APPINSIGHTS_CONNECTION_NAME string = applicationInsightsConnectionName
output AZURE_APPLICATION_INSIGHTS_RESOURCE_ID string = applicationInsights.id
output AZURE_APPLICATION_INSIGHTS_APP_ID string = applicationInsights.properties.AppId
output AZURE_LOG_ANALYTICS_WORKSPACE_RESOURCE_ID string = logAnalyticsWorkspace.id
