import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { createApp } from './app.mjs'
import { readConfig } from './config.mjs'

const envPath = fileURLToPath(new URL('../.env', import.meta.url))
if (existsSync(envPath)) {
  process.loadEnvFile(envPath)
}

const config = readConfig()
const app = createApp({ config })

const server = app.listen(config.port, '0.0.0.0', () => {
  console.log(
    `Specialist Mesh chat listening on http://0.0.0.0:${config.port} ` +
      `(${config.mockAgent ? 'mock' : config.agentName})`,
  )
})

function shutdown(signal) {
  console.log(`Received ${signal}; shutting down.`)
  server.close((error) => {
    if (error) {
      console.error(error)
      process.exitCode = 1
    }
  })
}

process.on('SIGTERM', () => shutdown('SIGTERM'))
process.on('SIGINT', () => shutdown('SIGINT'))
