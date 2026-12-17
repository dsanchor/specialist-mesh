import crypto from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import express from 'express'
import { rateLimit } from 'express-rate-limit'
import helmet from 'helmet'
import { z } from 'zod'

import { readConfig, resolveAgentEndpoint } from './config.mjs'
import { FoundryClient, FoundryRequestError, streamMockResponse } from './foundry.mjs'

const chatRequestSchema = z.object({
  message: z.string().trim().min(1).max(12_000).optional(),
  approval: z.object({
    requestId: z.string().min(1).max(256),
    approve: z.boolean(),
  }).optional(),
  previousResponseId: z.string().max(256).optional().nullable(),
  conversationId: z.string().uuid(),
  clientId: z.string().min(8).max(128),
}).refine(
  ({ message, approval }) => Number(Boolean(message)) + Number(Boolean(approval)) === 1,
  { message: 'Supply exactly one message or approval decision.' },
)

function writeSse(response, event, data) {
  response.write(`event: ${event}\n`)
  response.write(`data: ${JSON.stringify(data)}\n\n`)
}

export function createApp({
  config = readConfig(),
  foundryClient,
  distPath = path.resolve(
    path.dirname(fileURLToPath(import.meta.url)),
    '../dist',
  ),
} = {}) {
  const app = express()
  app.disable('x-powered-by')
  app.set('trust proxy', 1)
  app.use(
    helmet({
      contentSecurityPolicy: {
        directives: {
          defaultSrc: ["'self'"],
          baseUri: ["'self'"],
          connectSrc: ["'self'"],
          fontSrc: ["'self'", 'data:'],
          formAction: ["'self'"],
          frameAncestors: ["'none'"],
          imgSrc: ["'self'", 'data:', 'blob:'],
          objectSrc: ["'none'"],
          scriptSrc: ["'self'"],
          styleSrc: ["'self'", "'unsafe-inline'"],
        },
      },
      crossOriginEmbedderPolicy: false,
    }),
  )
  app.use(express.json({ limit: '32kb' }))

  const chatLimiter = rateLimit({
    windowMs: 60_000,
    limit: Number.parseInt(process.env.CHAT_RATE_LIMIT_PER_MINUTE || '30', 10),
    standardHeaders: 'draft-8',
    legacyHeaders: false,
    message: {
      error: 'Too many chat requests. Please wait a moment and try again.',
    },
  })

  let configuredFoundryClient = foundryClient
  if (!config.mockAgent && !configuredFoundryClient) {
    configuredFoundryClient = new FoundryClient({
      endpoint: resolveAgentEndpoint(config),
      tokenScope: config.tokenScope,
      requestTimeoutMs: config.requestTimeoutMs,
    })
  }

  app.get('/healthz', (_request, response) => {
    response.json({
      status: 'ok',
      mode: config.mockAgent ? 'mock' : 'foundry',
      agent: config.agentName,
    })
  })

  app.get('/api/config', (_request, response) => {
    response.json({
      agentName: config.agentName,
      mode: config.mockAgent ? 'mock' : 'foundry',
      publicDemo: true,
    })
  })

  app.post('/api/chat', chatLimiter, async (request, response) => {
    const parsed = chatRequestSchema.safeParse(request.body)
    if (!parsed.success) {
      response.status(400).json({
        error: 'The chat request is invalid.',
        details: parsed.error.issues.map((issue) => issue.message),
      })
      return
    }

    const abortController = new AbortController()
    request.on('close', () => {
      if (!request.complete) {
        abortController.abort()
      }
    })

    response.status(200)
    response.setHeader('Content-Type', 'text/event-stream; charset=utf-8')
    response.setHeader('Cache-Control', 'no-cache, no-transform')
    response.setHeader('Connection', 'keep-alive')
    response.setHeader('X-Accel-Buffering', 'no')
    response.flushHeaders()

    const emitDelta = (text) => {
      if (text) {
        writeSse(response, 'delta', { text })
      }
    }
    const emitMetadata = (metadata) => {
      writeSse(response, 'metadata', metadata)
    }
    const emitApproval = (approval) => {
      writeSse(response, 'approval', approval)
    }

    try {
      if (config.mockAgent) {
        await streamMockResponse({
          input: parsed.data.message || '',
          signal: abortController.signal,
          onDelta: emitDelta,
          onMetadata: emitMetadata,
        })
      } else {
        const safetyIdentifier = crypto
          .createHash('sha256')
          .update(parsed.data.clientId)
          .digest('hex')
          .slice(0, 32)
        if (parsed.data.approval) {
          console.info('Human approval decision received', {
            approvalRequestId: parsed.data.approval.requestId,
            approved: parsed.data.approval.approve,
          })
        }
        await configuredFoundryClient.stream({
          input: parsed.data.message,
          approvalResponse: parsed.data.approval
            ? {
                requestId: parsed.data.approval.requestId,
                approve: parsed.data.approval.approve,
              }
            : undefined,
          previousResponseId: parsed.data.previousResponseId || undefined,
          safetyIdentifier,
          signal: abortController.signal,
          onDelta: emitDelta,
          onMetadata: emitMetadata,
          onApprovalRequest: emitApproval,
        })
      }
      writeSse(response, 'done', {})
    } catch (error) {
      if (error?.name === 'AbortError' || abortController.signal.aborted) {
        return
      }
      console.error('Chat request failed', {
        status: error instanceof FoundryRequestError ? error.status : undefined,
        error: error.message,
      })
      writeSse(response, 'error', {
        message:
          'The agent could not complete this request. Please retry in a moment.',
      })
    } finally {
      response.end()
    }
  })

  app.use('/api', (_request, response) => {
    response.status(404).json({ error: 'API route not found.' })
  })

  app.use(express.static(distPath, {
    etag: true,
    index: false,
    maxAge: '1h',
  }))
  app.use((request, response, next) => {
    if (request.method !== 'GET' || path.extname(request.path)) {
      next()
      return
    }
    response.sendFile(path.join(distPath, 'index.html'))
  })

  return app
}
