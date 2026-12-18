import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

export class LocalSafety {
  #child; #pending = new Map(); #listeners = new Set(); #sequence = 0; #closed; #dead = false
  #receivingEvent = false; #retired = new Set()
  constructor() {
    // Use the OS executable, never a command from PATH or a configurable approval program.
    const executable = join(process.env.SystemRoot || 'C:\\Windows', 'System32/WindowsPowerShell/v1.0/powershell.exe')
    this.#child = spawn(executable, ['-NoLogo', '-NoProfile', '-NonInteractive', '-STA', '-File',
      fileURLToPath(new URL('./local-safety.ps1', import.meta.url))], { stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true })
    const lines = createInterface({ input: this.#child.stdout })
    const fail = () => {
      if (this.#dead) return
      this.#dead = true
      for (const fn of this.#listeners) fn({ event: 'unavailable' })
      for (const { reject } of this.#pending.values()) reject(new Error('Windows local safety channel unavailable'))
    }
    lines.on('line', line => {
      try {
        if (Buffer.byteLength(line) > 8192) throw Error('Oversized safety message')
        const value = JSON.parse(line)
        if (value.event) {
          if (!['revoked', 'expired', 'destroyed', 'stopped'].includes(value.event)) throw Error('Invalid safety event')
          // Native revocation is already sealed. Do not echo a cancel back into the next request.
          this.#receivingEvent = true
          try { for (const fn of this.#listeners) fn(value) }
          finally { this.#receivingEvent = false }
        } else {
          const retired = this.#retired.delete(value.id)
          const pending = this.#pending.get(value.id)
          if (!pending) { if (retired) return; throw Error('Unexpected safety response') }
          value.error ? pending.reject(new Error(value.error)) : pending.resolve(value)
        }
      } catch { fail() }
    })
    this.#child.on('error', fail)
    this.#child.stdin.on('error', fail)
    this.#closed = new Promise(resolve => this.#child.once('close', () => { fail(); lines.close(); resolve() }))
  }
  subscribe(fn) { this.#listeners.add(fn); return () => this.#listeners.delete(fn) }
  cancel() { if (!this.#dead) this.#child.stdin.write(JSON.stringify({ method: 'cancel' }) + '\n') }
  async call(method, args, signal) {
    if (this.#dead) throw Error('Windows local safety channel unavailable')
    signal?.throwIfAborted()
    const id = ++this.#sequence
    const abort = () => {
      if (!this.#receivingEvent) this.cancel() // a local revocation must not create a cancel feedback loop
      this.#retired.add(id)
      this.#pending.get(id)?.reject(signal?.reason ?? new Error('Windows local safety request timed out'))
    }
    // Cold PowerShell startup compiles the local form before it can answer.
    const timer = setTimeout(abort, method === 'ready' ? 15000 : method === 'request' ? 35000 : 3000)
    signal?.addEventListener('abort', abort, { once: true })
    try {
      const value = await new Promise((resolve, reject) => {
        this.#pending.set(id, { resolve, reject })
        this.#child.stdin.write(JSON.stringify({ ...args, id, method }) + '\n')
      })
      signal?.throwIfAborted()
      return value
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      this.#pending.delete(id)
    }
  }
  async dispose() {
    this.cancel()
    this.#child.stdin.end()
    await this.#closed
  }
}
