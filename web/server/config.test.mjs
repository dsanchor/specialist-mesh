import { describe, expect, it } from 'vitest'

import { resolveAgentEndpoint } from './config.mjs'
import {
  deduplicateFinalDelta,
  extractDelta,
  extractResponseMetadata,
  parseSseBlocks,
  parseSseEvent,
} from './responses.mjs'

describe('Foundry endpoint resolution', () => {
  it('builds the hosted agent Responses endpoint', () => {
    expect(
      resolveAgentEndpoint({
        agentEndpoint: '',
        projectEndpoint: 'https://smf.services.ai.azure.com/api/projects/smproj/',
        agentName: 'specialist-mesh',
      }),
    ).toBe(
      'https://smf.services.ai.azure.com/api/projects/smproj/agents/specialist-mesh/endpoint/protocols/openai/responses?api-version=v1',
    )
  })

  it('prefers an explicit endpoint', () => {
    expect(
      resolveAgentEndpoint({
        agentEndpoint: 'https://example.test/responses?api-version=v1',
        projectEndpoint: '',
        agentName: 'ignored',
      }),
    ).toBe('https://example.test/responses?api-version=v1')
  })
})

describe('Responses SSE parsing', () => {
  it('keeps an incomplete SSE block for the next chunk', () => {
    expect(parseSseBlocks('event: response.output_text.delta\ndata: {"delta":"Hi"}\n')).toEqual({
      complete: [],
      remainder: 'event: response.output_text.delta\ndata: {"delta":"Hi"}\n',
    })
  })

  it('extracts deltas and response identifiers', () => {
    const delta = parseSseEvent(
      'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"Hello"}',
    )
    const completed = parseSseEvent(
      'event: response.completed\ndata: {"type":"response.completed","response":{"id":"resp_123","agent_session_id":"session_123","output_text":"Hello"}}',
    )

    expect(extractDelta(delta)).toBe('Hello')
    expect(extractResponseMetadata(completed)).toMatchObject({
      responseId: 'resp_123',
      agentSessionId: 'session_123',
      outputText: 'Hello',
    })
    expect(
      extractResponseMetadata(
        parseSseEvent(
          'event: response.in_progress\ndata: {"type":"response.in_progress","response":{"id":"resp_123"}}',
        ),
      ),
    ).toEqual({ responseId: 'resp_123' })
  })

  it('suppresses a provider replay of the complete streamed text', () => {
    const current = 'This response is long enough to reproduce the final replay.'

    expect(deduplicateFinalDelta(current, current)).toBe('')
    expect(deduplicateFinalDelta('a', 'a')).toBe('a')
    expect(deduplicateFinalDelta(current, ' next')).toBe(' next')
  })
})
