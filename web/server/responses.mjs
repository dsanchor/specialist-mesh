export function parseSseBlocks(buffer) {
  const blocks = buffer.split(/\r?\n\r?\n/)
  return {
    complete: blocks.slice(0, -1),
    remainder: blocks.at(-1) ?? '',
  }
}

export function parseSseEvent(block) {
  let event = ''
  const data = []

  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      data.push(line.slice(5).trimStart())
    }
  }

  if (data.length === 0 || data.join('') === '[DONE]') {
    return { type: event || 'done', data: null }
  }

  const parsed = JSON.parse(data.join('\n'))
  return { type: event || parsed.type || 'message', data: parsed }
}

export function extractDelta(event) {
  if (!event?.data || typeof event.data !== 'object') {
    return ''
  }
  const { type } = event.data
  if (event.type === 'response.output_text.delta' || type === 'response.output_text.delta') {
    return typeof event.data.delta === 'string' ? event.data.delta : ''
  }
  return ''
}

export function deduplicateFinalDelta(currentText, delta) {
  if (!delta) {
    return ''
  }
  if (currentText.length >= 16 && delta === currentText) {
    return ''
  }
  return delta
}

export function extractResponseMetadata(event) {
  if (!event?.data || typeof event.data !== 'object') {
    return {}
  }
  const type = event.data.type || event.type
  if (type === 'response.created' || type === 'response.in_progress') {
    const response = event.data.response ?? event.data
    const metadata = {
      responseId: response.id,
    }
    if (typeof response.agent_session_id === 'string') {
      metadata.agentSessionId = response.agent_session_id
    }
    return metadata
  }
  if (type === 'response.completed') {
    const response = event.data.response ?? event.data
    const metadata = {
      responseId: response.id,
      outputText:
        typeof response.output_text === 'string' ? response.output_text : undefined,
      usage: response.usage,
    }
    if (typeof response.agent_session_id === 'string') {
      metadata.agentSessionId = response.agent_session_id
    }
    return metadata
  }
  return {}
}

export function extractApprovalRequest(event) {
  if (!event?.data || typeof event.data !== 'object') {
    return null
  }
  const item = event.data.item
  if (item?.type !== 'mcp_approval_request' || typeof item.id !== 'string') {
    return null
  }

  let args = item.arguments
  if (typeof args === 'string') {
    try {
      args = JSON.parse(args)
    } catch {
      // Preserve the original argument text when the platform supplied a non-JSON string.
    }
  }
  return {
    id: item.id,
    serverLabel: item.server_label,
    name: item.name,
    arguments: redactApprovalArguments(args),
  }
}

function redactApprovalArguments(value, key = '') {
  if (typeof key === 'string' && /password|secret|token|authorization/i.test(key)) {
    return '[redactado]'
  }
  if (Array.isArray(value)) {
    return value.map((item) => redactApprovalArguments(item))
  }
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value).map(([name, item]) => [
        name,
        redactApprovalArguments(item, name),
      ]),
    )
  }
  return value
}

export function extractCompletedText(payload) {
  if (typeof payload?.output_text === 'string') {
    return payload.output_text
  }

  const chunks = []
  for (const item of payload?.output ?? []) {
    for (const content of item?.content ?? []) {
      if (content?.type === 'output_text' && typeof content.text === 'string') {
        chunks.push(content.text)
      }
    }
  }
  return chunks.join('')
}
