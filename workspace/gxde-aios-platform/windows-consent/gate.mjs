import { randomUUID } from 'node:crypto'
import { performance } from 'node:perf_hooks'

const prefix = 'cua_driver_native__'
const reads = new Set(['get_window_state'])
const inputs = new Set(['click', 'type_text'])
const denied = message => Object.assign(new Error(message), { code: 'denied' })
const target = value => value && Number.isSafeInteger(value.pid) && value.pid > 0 &&
  Number.isSafeInteger(value.window_id) && value.window_id > 0

// Only the native, pipe-owned UI can answer a request. Neither config nor a tool can grant/reset.
export class WindowGate {
  #local; #lease; #busy; #stopped = false; #timer; #off; #stopSource; #reason
  constructor(local) {
    this.#local = local
    this.#off = local.subscribe(event => {
      if (event.event === 'stopped' || event.event === 'unavailable') {
        this.#stopped = true
        this.#stopSource = event.source ?? event.event
      }
      this.#invalidate(event.event)
    })
  }
  #currentLease() {
    const lease = this.#lease
    if (lease && (Date.now() >= lease.expiresAt || performance.now() >= lease.deadline))
      this.#invalidate('expired')
    return this.#lease
  }
  snapshot() {
    const lease = this.#currentLease()
    return lease ? { state: 'active', pid: lease.pid, window_id: lease.window_id,
      level: lease.level, expiresAt: lease.expiresAt } : this.#stopped
      ? { state: 'stopped', source: this.#stopSource ?? 'provider-disposed' }
      : { state: 'idle', ...(this.#reason ? { reason: this.#reason } : {}) }
  }
  #invalidate(reason) {
    this.#reason = reason
    clearTimeout(this.#timer)
    this.#lease = undefined
    this.#busy?.controller.abort(denied('Windows local permission ' + reason))
  }
  #live() {
    if (this.#stopped) throw denied('Windows emergency stop is terminal; remote reset is forbidden')
  }
  async acquire(args, exec) {
    this.#live()
    if (!exec?.agent?.id) throw denied('A live DSH agent is required')
    if (this.#busy || this.#lease) throw denied('A window request or lease already exists')
    if (!target(args) || !['observe', 'control'].includes(args.level) ||
      !Number.isSafeInteger(args.ttlMs) || args.ttlMs < 1 || args.ttlMs > 300000 ||
      Object.keys(args).some(key => !['pid', 'window_id', 'level', 'ttlMs'].includes(key)))
      throw denied('One exact HWND/PID and a finite lease of at most 300000 ms are required')
    const controller = new AbortController()
    const signal = exec.signal ? AbortSignal.any([exec.signal, controller.signal]) : controller.signal
    this.#busy = { controller, owner: exec.agent }
    try {
      signal.throwIfAborted()
      const reply = await this.#local.call('request', args, signal)
      this.#live(); signal.throwIfAborted()
      if (!reply.approved || !reply.identity || !Number.isSafeInteger(reply.expiresAt))
        throw denied('Local owner did not consent' + (reply.reason ? ': ' + reply.reason : ''))
      const remaining = Math.min(args.ttlMs, reply.expiresAt - Date.now())
      if (remaining <= 0) throw denied('Windows local lease expired before admission')
      this.#lease = { ...args, owner: exec.agent, identity: reply.identity, expiresAt: reply.expiresAt,
        deadline: performance.now() + remaining, session: 'gxde-window-' + randomUUID() }
      this.#timer = setTimeout(() => this.#invalidate('expired'), remaining)
      this.#timer.unref?.()
      return this.snapshot()
    } finally { this.#busy = undefined }
  }
  async run(name, args, exec, invoke) {
    this.#live()
    if (this.#busy) throw denied('Another Windows operation is pending')
    const lease = this.#currentLease(), method = name.startsWith(prefix) ? name.slice(prefix.length) : ''
    if (!lease || lease.owner !== exec?.agent) throw denied('No local window lease for this live agent')
    if (!reads.has(method) && !inputs.has(method)) throw denied('This operation is not bounded to the locally approved window')
    if (!target(args) || args.pid !== lease.pid || args.window_id !== lease.window_id ||
      args.target !== undefined || (args.scope !== undefined && args.scope !== 'window') ||
      (args.delivery_mode !== undefined && args.delivery_mode !== 'background') || args.screenshot_out_file !== undefined)
      throw denied('Only the exact leased HWND/PID and background delivery are permitted')
    if (inputs.has(method) && lease.level !== 'control') throw denied('Observation is not input permission')
    const controller = new AbortController()
    const signal = exec.signal ? AbortSignal.any([exec.signal, controller.signal]) : controller.signal
    this.#busy = { controller, owner: exec.agent }
    try {
      signal.throwIfAborted()
      const check = await this.#local.call('check', { identity: lease.identity }, signal)
      if (!check.valid) {
        this.#invalidate('target destroyed, revoked or expired')
        throw denied('The locally approved window lease is no longer valid')
      }
      this.#live(); signal.throwIfAborted()
      // Session labels are lifecycle only. The private label cannot acquire or restore permission.
      const bounded = { ...args, session: lease.session }
      // A valid native reply can arrive after expiry, before the timer has run.
      if (this.#currentLease() !== lease) throw denied('Windows local permission expired before dispatch')
      const result = await invoke(bounded, signal)
      signal.throwIfAborted()
      if (this.#currentLease() !== lease) throw denied('Windows local permission expired or was revoked during execution')
      return result
    } finally { this.#busy = undefined }
  }
  revokeOwner(agent) {
    if (this.#lease?.owner === agent || this.#busy?.owner === agent) {
      this.#invalidate('agent disposed')
      this.#local.cancel()
    }
  }
  stop() { this.#stopped = true; this.#invalidate('stopped') }
  async dispose() {
    this.stop()
    this.#off()
    await this.#local.dispose()
  }
}
