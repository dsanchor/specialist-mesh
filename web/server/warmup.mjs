export class SessionWarmupRegistry {
  constructor({
    ttlMs = 20 * 60 * 1000,
    maxEntries = 8,
    now = () => Date.now(),
  } = {}) {
    this.ttlMs = ttlMs
    this.maxEntries = maxEntries
    this.now = now
    this.entries = new Map()
  }

  start(key, warm) {
    this.purgeExpired()
    const existing = this.entries.get(key)
    if (existing) {
      existing.lastAccess = this.now()
      return existing.promise
    }
    if (this.entries.size >= this.maxEntries && !this.evictOneCompletedEntry()) {
      throw new Error('The demo warmup capacity is currently full.')
    }

    const entry = {
      promise: undefined,
      result: undefined,
      error: undefined,
      lastAccess: this.now(),
    }
    entry.promise = Promise.resolve()
      .then(warm)
      .then((result) => {
        entry.result = result
        return result
      })
      .catch((error) => {
        entry.error = error
        throw error
      })
    entry.promise.catch(() => {})
    this.entries.set(key, entry)
    return entry.promise
  }

  async resolve(key, timeoutMs) {
    this.purgeExpired()
    const entry = this.entries.get(key)
    if (!entry) return undefined
    entry.lastAccess = this.now()
    if (entry.result) return entry.result
    if (entry.error) return undefined

    let timeout
    try {
      return await Promise.race([
        entry.promise,
        new Promise((resolve) => {
          timeout = setTimeout(() => resolve(undefined), timeoutMs)
        }),
      ])
    } catch {
      return undefined
    } finally {
      clearTimeout(timeout)
    }
  }

  consume(key) {
    this.entries.delete(key)
  }

  purgeExpired() {
    const cutoff = this.now() - this.ttlMs
    for (const [key, entry] of this.entries) {
      if (entry.lastAccess < cutoff) {
        this.entries.delete(key)
      }
    }
  }

  evictOneCompletedEntry() {
    let oldestKey
    let oldestAccess = Number.POSITIVE_INFINITY
    for (const [key, entry] of this.entries) {
      if (
        (entry.result !== undefined || entry.error !== undefined) &&
        entry.lastAccess < oldestAccess
      ) {
        oldestKey = key
        oldestAccess = entry.lastAccess
      }
    }
    if (oldestKey === undefined) return false
    this.entries.delete(oldestKey)
    return true
  }
}
