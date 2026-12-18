import type { ApprovalRequest, ChatMetadata } from './types'

export interface ChatRequest {
  message?: string
  approval?: {
    requestId: string
    approve: boolean
  }
  clientId: string
  conversationId: string
  previousResponseId?: string
}

interface StreamCallbacks {
  onDelta: (delta: string) => void
  onMetadata: (metadata: ChatMetadata) => void
  onApprovalRequest?: (approval: ApprovalRequest) => void
}

export async function warmupConversation(
  clientId: string,
  conversationId: string,
) {
  const response = await fetch('/api/warmup', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      clientId,
      conversationId,
    }),
  })
  if (!response.ok) {
    throw new Error(`Agent warmup failed (${response.status}).`)
  }
}

function parseSseBlocks(buffer: string) {
  const blocks = buffer.split(/\r?\n\r?\n/)
  return {
    complete: blocks.slice(0, -1),
    remainder: blocks.at(-1) ?? '',
  }
}

function parseEvent(block: string) {
  let event = 'message'
  const lines: string[] = []
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      lines.push(line.slice(5).trimStart())
    }
  }
  return {
    event,
    data: lines.length ? JSON.parse(lines.join('\n')) : {},
  }
}

export async function streamChat(
  request: ChatRequest,
  signal: AbortSignal,
  callbacks: StreamCallbacks,
) {
  const response = await fetch('/api/chat', {
    method: 'POST',
    headers: {
      Accept: 'text/event-stream',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(request),
    signal,
  })

  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new Error(payload.error || `Chat request failed (${response.status}).`)
  }
  if (!response.body) {
    throw new Error('The server did not return a response stream.')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  const consumeEvent = (block: string) => {
    const parsed = parseEvent(block)
    if (parsed.event === 'delta') {
      callbacks.onDelta(parsed.data.text ?? '')
    } else if (parsed.event === 'metadata') {
      callbacks.onMetadata(parsed.data as ChatMetadata)
    } else if (parsed.event === 'approval') {
      callbacks.onApprovalRequest?.(parsed.data as ApprovalRequest)
    } else if (parsed.event === 'error') {
      throw new Error(parsed.data.message || 'The agent request failed.')
    }
  }

  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    const parsed = parseSseBlocks(buffer)
    buffer = parsed.remainder
    for (const block of parsed.complete) {
      if (block.trim()) {
        consumeEvent(block)
      }
    }
    if (done) break
  }

  if (buffer.trim()) {
    consumeEvent(buffer)
  }
}
