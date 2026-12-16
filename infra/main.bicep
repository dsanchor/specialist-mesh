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
      capacity: 1
    }
  }
]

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
  }
}

output AZURE_RESOURCE_GROUP string = resourceGroup().name
output AZURE_AI_ACCOUNT_NAME string = account.name
output AZURE_AI_PROJECT_NAME string = foundryProjectName
output AZURE_AI_PROJECT_ID string = account::project.id
output FOUNDRY_PROJECT_ENDPOINT string = 'https://${account.name}.services.ai.azure.com/api/projects/${foundryProjectName}'
output AZURE_FOUNDRY_RESOURCE_ENDPOINT string = 'https://${account.name}.services.ai.azure.com'
output AZURE_AI_PROJECT_APPINSIGHTS_CONNECTION_NAME string = ''
output AZURE_APPLICATION_INSIGHTS_RESOURCE_ID string = ''
output AZURE_APPLICATION_INSIGHTS_APP_ID string = ''
output AZURE_LOG_ANALYTICS_WORKSPACE_RESOURCE_ID string = ''
