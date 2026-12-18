import { describe, expect, it, vi } from 'vitest'

import { SessionWarmupRegistry } from './warmup.mjs'

describe('session warmup registry', () => {
  it('deduplicates concurrent warmups per conversation', async () => {
    const registry = new SessionWarmupRegistry()
    const warm = vi.fn(async () => ({
      responseId: 'response_warm',
      agentSessionId: 'session_warm',
    }))

    const first = registry.start('client:conversation', warm)
    const second = registry.start('client:conversation', warm)
    const firstResult = await first
    const secondResult = await second

    expect(warm).toHaveBeenCalledTimes(1)
    expect(secondResult).toEqual(firstResult)
    expect(await registry.resolve('client:conversation', 10)).toEqual(firstResult)
  })

  it('expires completed warmups', async () => {
    let now = 1_000
    const registry = new SessionWarmupRegistry({
      ttlMs: 100,
      now: () => now,
    })
    await registry.start('client:conversation', async () => ({
      responseId: 'response_warm',
      agentSessionId: 'session_warm',
    }))

    now += 101

    expect(await registry.resolve('client:conversation', 10)).toBeUndefined()
  })

  it('rejects new warmups while in-flight capacity is full', async () => {
    const registry = new SessionWarmupRegistry({ maxEntries: 1 })
    let release
    registry.start(
      'client:one',
      () => new Promise((resolve) => {
        release = resolve
      }),
    )
    await Promise.resolve()

    expect(() => registry.start('client:two', async () => ({}))).toThrow(
      'capacity',
    )
    release({})
  })
})
