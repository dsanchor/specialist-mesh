import { DefaultAzureCredential } from '@azure/identity'

import {
  deduplicateFinalDelta,
  extractApprovalRequest,
  extractCompletedText,
  extractDelta,
  extractResponseMetadata,
  parseSseBlocks,
  parseSseEvent,
} from './responses.mjs'

export class FoundryClient {
  constructor({
    endpoint,
    tokenScope,
    requestTimeoutMs,
    credential = new DefaultAzureCredential(),
    fetchImpl = globalThis.fetch,
  }) {
    this.endpoint = endpoint
    this.tokenScope = tokenScope
    this.requestTimeoutMs = requestTimeoutMs
    this.credential = credential
    this.fetchImpl = fetchImpl
  }

  async stream({
    input,
    approvalResponse,
    previousResponseId,
    agentSessionId,
    safetyIdentifier,
    signal,
    onDelta,
    onMetadata,
    onApprovalRequest,
  }) {
    const timeoutSignal = AbortSignal.timeout(this.requestTimeoutMs)
    const requestSignal = signal
      ? AbortSignal.any([signal, timeoutSignal])
      : timeoutSignal
    const token = await this.credential.getToken(this.tokenScope)
    if (!token?.token) {
      throw new Error('Foundry access token could not be acquired.')
    }

    const body = {
      input: approvalResponse
        ? [{
            type: 'mcp_approval_response',
            approval_request_id: approvalResponse.requestId,
            approve: approvalResponse.approve,
          }]
        : input,
      stream: true,
      store: true,
      safety_identifier: safetyIdentifier,
      ...(previousResponseId ? { previous_response_id: previousResponseId } : {}),
      ...(agentSessionId ? { agent_session_id: agentSessionId } : {}),
    }
    const response = await this.fetchImpl(this.endpoint, {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        Authorization: `Bearer ${token.token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
      signal: requestSignal,
    })

    if (!response.ok) {
      const details = await response.text()
      throw new FoundryRequestError(response.status, details)
    }

    const contentType = response.headers.get('content-type') || ''
    if (!contentType.includes('text/event-stream')) {
      const payload = await response.json()
      for (const item of payload.output ?? []) {
        const approval = extractApprovalRequest({ data: { item } })
        if (approval) {
          onApprovalRequest?.(approval)
        }
      }
      onDelta(extractCompletedText(payload))
      onMetadata({
        responseId: payload.id,
        agentSessionId:
          typeof payload.agent_session_id === 'string'
            ? payload.agent_session_id
            : undefined,
        usage: payload.usage,
        completed: true,
      })
      return
    }

    const decoder = new TextDecoder()
    let buffer = ''
    let text = ''
    let metadata = {}
    const approvalIds = new Set()

    for await (const chunk of response.body) {
      buffer += decoder.decode(chunk, { stream: true })
      const parsed = parseSseBlocks(buffer)
      buffer = parsed.remainder

      for (const block of parsed.complete) {
        if (!block.trim()) {
          continue
        }
        const event = parseSseEvent(block)
        const approval = extractApprovalRequest(event)
        if (approval && !approvalIds.has(approval.id)) {
          approvalIds.add(approval.id)
          onApprovalRequest?.(approval)
        }
        const delta = deduplicateFinalDelta(text, extractDelta(event))
        if (delta) {
          text += delta
          onDelta(delta)
        }

        const nextMetadata = extractResponseMetadata(event)
        if (Object.keys(nextMetadata).length > 0) {
          metadata = { ...metadata, ...nextMetadata }
          onMetadata(metadata)
          if (nextMetadata.outputText && !text) {
            text = nextMetadata.outputText
            onDelta(text)
          }
        }

        if (
          event.type === 'response.failed' ||
          event.data?.type === 'response.failed'
        ) {
          throw new Error(
            event.data?.response?.error?.message || 'The Foundry agent failed.',
          )
        }
      }
    }

    buffer += decoder.decode()
    if (buffer.trim()) {
      try {
        const event = parseSseEvent(buffer)
        const delta = deduplicateFinalDelta(text, extractDelta(event))
        if (delta) {
          text += delta
          onDelta(delta)
        }
      } catch {
        // A trailing partial event is not authoritative.
      }
    }

    onMetadata({ ...metadata, completed: true })
  }

  async warmup({ input, safetyIdentifier, signal }) {
    let metadata = {}
    await this.stream({
      input,
      safetyIdentifier,
      signal,
      onDelta: () => {},
      onMetadata: (next) => {
        metadata = { ...metadata, ...next }
      },
    })
    if (
      typeof metadata.responseId !== 'string' ||
      typeof metadata.agentSessionId !== 'string'
    ) {
      throw new Error('Foundry warmup did not return a hosted session.')
    }
    return {
      responseId: metadata.responseId,
      agentSessionId: metadata.agentSessionId,
    }
  }
}

export class FoundryRequestError extends Error {
  constructor(status, details) {
    super(`Foundry returned ${status}.`)
    this.name = 'FoundryRequestError'
    this.status = status
    this.details = details
  }
}

export async function streamMockResponse({ input, signal, onDelta, onMetadata }) {
  const responseText =
    `Respuesta de prueba local. La aplicación recibió la consulta y la preparó para ` +
    `enviarla a Specialist Mesh.\n\n**Consulta recibida:** ${input}\n\n` +
    `En Azure, esta respuesta se sustituye por la salida del agente desplegado.`
  const responseId = `mock_${crypto.randomUUID()}`

  onMetadata({ responseId, completed: false })
  const chunks = responseText.match(/.{1,24}/gs) ?? [responseText]
  for (const chunk of chunks) {
    if (signal?.aborted) {
      throw new DOMException('The operation was aborted.', 'AbortError')
    }
    onDelta(chunk)
    await new Promise((resolve) => setTimeout(resolve, 18))
  }
  onMetadata({ responseId, completed: true })
}
