import { execFile, spawn } from 'node:child_process'
import { promisify } from 'node:util'

const runFile = promisify(execFile)
const limit = 17 * 1024 * 1024
const empty = state => Object.freeze({ version: 1, state, level: null, expiresAt: null })
function validate(value) {
  if (value?.version !== 1) throw Error('Invalid native safety version')
  if (value.state === 'active' && ['observe', 'control'].includes(value.level) && Number.isSafeInteger(value.expiresAt))
    return Object.freeze({ version: 1, state: 'active', level: value.level, expiresAt: value.expiresAt })
  if (['idle', 'stopped', 'unavailable'].includes(value.state) && value.level === null && value.expiresAt === null) return empty(value.state)
  throw Error('Malformed native safety state')
}

// Exactly one supervised helper per provider lifetime. No restart after stop, ambiguous dispatch, or transport loss.
export class NativeSession {
  #exe; #child; #closed; #blocked = false; #pending; #seq = 0; #listeners = new Set(); #view
  constructor(executable) {
    this.#exe = executable
    this.#view = empty(executable ? 'idle' : 'unavailable')
    this.safety = Object.freeze({
      snapshot: () => this.#view,
      subscribe: listener => {
        this.#listeners.add(listener)
        try { listener(this.#view) } catch (e) { this.#listeners.delete(listener); throw e }
        return () => this.#listeners.delete(listener)
      },
      requestStop: () => this.#requestStop(),
    })
  }
  #publish(view) {
    if (this.#view.state === view.state && this.#view.level === view.level && this.#view.expiresAt === view.expiresAt) return
    this.#view = view
    for (const fn of this.#listeners) {
      if (this.#view !== view) break // a listener may synchronously request stop
      try { fn(view) } catch { /* an observer cannot inhibit a stop */ }
    }
  }
  #start() {
    if (this.#child) return
    if (!this.#exe || this.#blocked) throw Error('Native desktop helper unavailable or stopped')
    const child = spawn(this.#exe, ['--supervised'], { stdio: ['pipe', 'pipe', 'inherit', 'pipe'], shell: false })
    this.#child = child
    let expectedStop = false
    let parts = [], length = 0
    const fail = reason => { this.#blocked = true; this.#pending?.reject(reason); this.#signalStop() }
    child.stdout.on('data', chunk => {
      try {
        let pos = 0
        while (pos < chunk.length) {
          const end = chunk.indexOf(10, pos), part = chunk.subarray(pos, end < 0 ? chunk.length : end)
          if ((length += part.length) > limit) throw Error('Oversized native response')
          parts.push(part)
          if (end < 0) break
          const frame = JSON.parse(Buffer.concat(parts, length).toString('utf8')); parts = []; length = 0; pos = end + 1
          if (frame.event === 'safety') {
            const view = validate(frame.value)
            if (view.state === 'stopped') { expectedStop = this.#blocked = true }
            if (!this.#blocked || view.state === 'stopped') this.#publish(view)
          } else {
            const pending = this.#pending
            if (!pending || frame.id !== pending.id) throw Error('Unexpected native response id')
            if (frame.error) pending.reject(Object.assign(Error(frame.error.message), { code: frame.error.code }))
            else if (!this.#blocked && frame.result && typeof frame.result === 'object') pending.resolve(frame.result)
            else pending.reject(Error('Native desktop session stopped or invalid response'))
          }
        }
      } catch (e) { fail(e) }
    })
    child.stdin.on('error', fail); child.stdio[3].on('error', () => {}); child.on('error', fail)
    this.#closed = new Promise(resolve => child.once('close', () => {
      this.#blocked = true; this.#child = null; this.#pending?.reject(Error('Native desktop helper exited'))
      this.#publish(empty(expectedStop || this.#stopping ? 'stopped' : 'unavailable')); resolve()
    }))
  }
  #stopping = false
  #disposed = false
  #emergency
  #signalStop(byte) {
    const pipe = this.#child?.stdio[3]
    if (pipe && !pipe.destroyed && !pipe.writableEnded) pipe.end(byte)
  }
  #requestStop() {
    if (this.#emergency) return this.#emergency
    if (this.#disposed) return Promise.reject(Error('Native desktop session is disposed'))
    // Install the receipt before notifying synchronous subscribers. The byte
    // interrupts pending input; only --stop confirms that the lock persisted.
    const persisted = Promise.resolve().then(() => runFile(this.#exe, ['--stop'], {
      timeout: 3500, killSignal: 'SIGKILL',
    }))
    const closed = this.#closed
    this.#emergency = persisted.catch(cause => {
      throw new Error('Native emergency stop was not confirmed', { cause })
    }).finally(() => closed)
    this.#signalStop('!')
    void this.stop()
    return this.#emergency
  }
  async stop() {
    if (this.#stopping) return this.#closed
    this.#stopping = this.#blocked = true
    const child = this.#child
    this.#signalStop()
    this.#publish(empty('stopped')) // seal cached capabilities before awaiting native quiescence
    if (!child) return
    const timeout = setTimeout(() => { child.kill('SIGKILL') }, 3500); timeout.unref()
    try { await this.#closed } finally { clearTimeout(timeout) }
  }
  async dispose() {
    // The stop-only process can outlive the supervised child, or run without one.
    // Join it only at final unload, never from the interrupt path that starts it.
    await this.stop()
    this.#disposed = true
    await this.#emergency
  }
  async call(method, params, signal) {
    signal?.throwIfAborted()
    if (this.#blocked) throw Error('Native desktop session is terminal')
    if (this.#pending) throw Error('Another native operation is pending')
    const id = ++this.#seq, data = JSON.stringify({ id, method, params }) + '\n'
    if (Buffer.byteLength(data) > 256 * 1024) throw RangeError('Native request too large')
    this.#start()
    const abort = () => { void this.stop() }
    const timeout = setTimeout(abort, 125000); timeout.unref()
    signal?.addEventListener('abort', abort, { once: true })
    try {
      return await new Promise((resolve, reject) => {
        this.#pending = { id, resolve, reject }; this.#child.stdin.write(data)
      })
    } finally {
      clearTimeout(timeout); signal?.removeEventListener('abort', abort); this.#pending = undefined
    }
  }
}
