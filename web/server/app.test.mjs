import request from 'supertest'
import { describe, expect, it } from 'vitest'

import { createApp } from './app.mjs'

const mockConfig = {
  agentEndpoint: '',
  agentName: 'specialist-mesh',
  projectEndpoint: '',
  tokenScope: 'https://ai.azure.com/.default',
  mockAgent: true,
  port: 8080,
  requestTimeoutMs: 30_000,
}

describe('chat BFF', () => {
  it('reports its mode and agent', async () => {
    const response = await request(createApp({ config: mockConfig })).get('/api/config')

    expect(response.status).toBe(200)
    expect(response.body).toMatchObject({
      agentName: 'specialist-mesh',
      mode: 'mock',
    })
  })

  it('rejects an invalid chat request', async () => {
    const response = await request(createApp({ config: mockConfig }))
      .post('/api/chat')
      .send({ message: '' })

    expect(response.status).toBe(400)
  })

  it('streams mock chat events', async () => {
    const response = await request(createApp({ config: mockConfig }))
      .post('/api/chat')
      .buffer(true)
      .set('Accept', 'text/event-stream')
      .send({
        message: 'Explain Cuenta Aurora',
        clientId: 'browser-client-123',
        conversationId: crypto.randomUUID(),
      })

    expect(response.status).toBe(200)
    expect(response.headers['content-type']).toContain('text/event-stream')
    expect(response.text).toContain('event: delta')
    expect(response.text).toContain('event: metadata')
    expect(response.text).toContain('event: done')
  })

  it('prepares a hidden hosted session and reuses it for the first chat', async () => {
    const warmupCalls = []
    const chatCalls = []
    const foundryClient = {
      warmup: async (options) => {
        warmupCalls.push(options)
        return {
          responseId: 'response_warmup',
          agentSessionId: 'hosted_session_warm',
        }
      },
      stream: async (options) => {
        chatCalls.push(options)
        options.onMetadata({ responseId: 'response_chat', completed: true })
      },
    }
    const app = createApp({
      config: { ...mockConfig, mockAgent: false },
      foundryClient,
    })
    const clientId = 'browser-client-123'
    const conversationId = crypto.randomUUID()

    const warmup = await request(app)
      .post('/api/warmup')
      .send({ clientId, conversationId })

    expect(warmup.status).toBe(200)
    expect(warmup.body).toEqual({ status: 'ready' })
    expect(warmup.body.agentSessionId).toBeUndefined()

    const response = await request(app)
      .post('/api/chat')
      .buffer(true)
      .set('Accept', 'text/event-stream')
      .send({
        message: 'Muestra el saldo de cust_acme.',
        clientId,
        conversationId,
      })

    expect(response.status).toBe(200)
    expect(warmupCalls).toHaveLength(1)
    expect(warmupCalls[0].input).toContain('__SPECIALIST_MESH_HOSTED_AGENT_WARMUP_V1__')
    expect(chatCalls[0]).toMatchObject({
      previousResponseId: 'response_warmup',
      agentSessionId: 'hosted_session_warm',
    })
    expect(response.text).not.toContain('response_warmup')
    expect(response.text).not.toContain('hosted_session_warm')
  })

  it('rejects reserved warmup controls from the public chat route', async () => {
    const response = await request(createApp({ config: mockConfig }))
      .post('/api/chat')
      .send({
        message: '__SPECIALIST_MESH_HOSTED_AGENT_WARMUP_V1__',
        clientId: 'browser-client-123',
        conversationId: crypto.randomUUID(),
      })

    expect(response.status).toBe(400)
  })

  it('forwards a human approval decision to Foundry', async () => {
    let received
    const foundryClient = {
      stream: async (options) => {
        received = options
        options.onMetadata({ responseId: 'response_approved', completed: true })
      },
    }
    const response = await request(
      createApp({
        config: { ...mockConfig, mockAgent: false },
        foundryClient,
      }),
    )
      .post('/api/chat')
      .buffer(true)
      .set('Accept', 'text/event-stream')
      .send({
        approval: {
          requestId: 'mcpr_123',
          approve: true,
        },
        previousResponseId: 'response_pending',
        clientId: 'browser-client-123',
        conversationId: crypto.randomUUID(),
      })

    expect(response.status).toBe(200)
    expect(received).toMatchObject({
      approvalResponse: {
        requestId: 'mcpr_123',
        approve: true,
      },
      previousResponseId: 'response_pending',
    })
    expect(response.text).toContain('event: done')
  })
})
