export const DEFAULT_AGENT_NAME = 'specialist-mesh'

export function readConfig(environment = process.env) {
  return {
    agentEndpoint: environment.ORCHESTRATOR_AGENT_ENDPOINT?.trim() || '',
    agentName: environment.ORCHESTRATOR_AGENT_NAME?.trim() || DEFAULT_AGENT_NAME,
    projectEndpoint: environment.FOUNDRY_PROJECT_ENDPOINT?.trim() || '',
    tokenScope: environment.FOUNDRY_TOKEN_SCOPE?.trim() || 'https://ai.azure.com/.default',
    mockAgent: environment.MOCK_AGENT === 'true',
    port: Number.parseInt(environment.PORT || '8080', 10),
    requestTimeoutMs: Number.parseInt(
      environment.ORCHESTRATOR_REQUEST_TIMEOUT_MS || '180000',
      10,
    ),
  }
}

export function resolveAgentEndpoint({
  agentEndpoint,
  projectEndpoint,
  agentName,
}) {
  if (agentEndpoint) {
    return new URL(agentEndpoint).toString()
  }
  if (!projectEndpoint) {
    throw new Error(
      'ORCHESTRATOR_AGENT_ENDPOINT or FOUNDRY_PROJECT_ENDPOINT is required.',
    )
  }
  const base = projectEndpoint.replace(/\/+$/, '')
  return `${base}/agents/${encodeURIComponent(agentName)}/endpoint/protocols/openai/responses?api-version=v1`
}
