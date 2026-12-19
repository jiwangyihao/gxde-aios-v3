import { test } from 'node:test'
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'
import { WindowGate } from '../gate.mjs'

// Deterministic authority double only. These tests are NOT human consent or physical-stop evidence.
class Local {
  listeners = new Set(); valid = true; approved = false; request
  subscribe(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn) }
  emit(event, source) { this.valid = false; for (const fn of this.listeners) fn({ event, source }) }
  async call(method, args, signal) {
    signal?.throwIfAborted()
    if (method === 'check') return { valid: this.valid }
    if (this.request) return this.request(signal)
    return { approved: this.approved, identity: 'native-window-generation', expiresAt: Date.now() + args.ttlMs }
  }
  cancel() { this.emit('revoked') }
  async dispose() {}
}
const bounds = { pid: 42, window_id: 99 }, agent = { id: 'agent' }
const exec = { agent, signal: new AbortController().signal }
const permission = (level = 'control', ttlMs = 10000) => ({ ...bounds, level, ttlMs })
const read = 'cua_driver_native__get_window_state', type = 'cua_driver_native__type_text'
const context = t => {
  const local = new Local(), gate = new WindowGate(local)
  t.after(() => gate.dispose())
  return { local, gate }
}
const abortable = signal => new Promise((_, reject) => {
  signal.throwIfAborted()
  signal.addEventListener('abort', () => reject(signal.reason), { once: true })
})

test('default deny, absent local consent and invalid finite bounds never dispatch', async t => {
  const { gate } = context(t)
  let calls = 0
  const invoke = () => { calls++; return {} }
  await assert.rejects(gate.run(read, bounds, exec, invoke), /No local window lease/)
  await assert.rejects(gate.acquire(permission(), exec), /did not consent/)
  for (const ttlMs of [0, -1, 300001, Infinity, 1.5])
    await assert.rejects(gate.acquire(permission('observe', ttlMs), exec), /finite lease/)
  for (const args of [{ ...permission(), approved: true }, { ...permission(), window_id: 0 }, { ...permission(), pid: 0 }])
    await assert.rejects(gate.acquire(args, exec), /finite lease/)
  assert.equal(calls, 0)
})

test('local observe lease permits only exact-window reads, not control, routes or lifecycle resets', async t => {
  const { local, gate } = context(t); local.approved = true
  await gate.acquire(permission('observe'), exec)
  let calls = 0
  const invoke = async args => { calls++; assert.match(args.session, /^gxde-window-/); return { text: 'owned' } }
  assert.deepEqual(await gate.run(read, bounds, exec, invoke), { text: 'owned' })
  await assert.rejects(gate.run(type, { ...bounds, text: 'forbidden' }, exec, invoke), /not input permission/)
  for (const args of [{ ...bounds, window_id: 100 }, { ...bounds, pid: 43 }, { ...bounds, scope: 'desktop' },
    { ...bounds, target: { kind: 'desktop' } }, { ...bounds, delivery_mode: 'foreground' },
    { ...bounds, screenshot_out_file: '/other' }])
    await assert.rejects(gate.run(read, args, exec, invoke), /exact leased/)
  for (const method of ['start_session', 'end_session', 'get_desktop_state', 'list_apps', 'reset', 'grant'])
    await assert.rejects(gate.run('cua_driver_native__' + method, bounds, exec, invoke), /not bounded/)
  await assert.rejects(gate.run(read, bounds, { ...exec, agent: { id: agent.id } }, invoke), /live agent/)
  assert.equal(calls, 1)
})

test('observe denies dispatch when either deadline is reached while awaiting a valid window check', async t => {
  const { local, gate } = context(t); local.approved = true
  let wall = 0, monotonic = 0
  t.mock.method(Date, 'now', () => wall)
  t.mock.method(performance, 'now', () => monotonic)
  const ttlMs = 10000
  for (const clock of ['wall', 'monotonic']) {
    let reads = 0
    const observe = () => gate.run(read, bounds, exec, () => ++reads)
    await gate.acquire(permission('observe', ttlMs), exec)
    wall += ttlMs - 1; monotonic += ttlMs - 1
    assert.equal(await observe(), 1)
    const pending = observe() // Local.check has answered; run resumes in a microtask.
    if (clock === 'wall') wall++
    else monotonic++
    await assert.rejects(pending, { code: 'denied', message: /expired/ })
    assert.deepEqual(gate.snapshot(), { state: 'idle', reason: 'expired' })
    wall++; monotonic++
    await assert.rejects(observe(), /No local window lease/)
    assert.equal(reads, 1)
  }
})

test('expiry aborts in-flight work, rejects late success and denies subsequent work', async t => {
  const { local, gate } = context(t); local.approved = true
  await gate.acquire(permission('control', 30), exec)
  let delivered = 0
  const running = gate.run(type, { ...bounds, text: 'bounded' }, exec, async (_args, signal) => {
    delivered++
    return abortable(signal)
  })
  await Promise.all([assert.rejects(running, /expired/), delay(50)])
  await assert.rejects(gate.run(read, bounds, exec, () => { delivered++ }), /No local window lease/)
  assert.equal(delivered, 1)
  local.valid = true
  await gate.acquire(permission('observe', 25), exec)
  await assert.rejects(gate.run(read, bounds, exec, async () => { await delay(45); return 'too late' }), /expired/)
})

for (const event of ['revoked', 'destroyed', 'stopped', 'unavailable']) {
  test(`${event} aborts in-flight input and old HWND/PID never restores a lease`, async t => {
    const { local, gate } = context(t); local.approved = true
    await gate.acquire(permission(), exec)
    const started = Promise.withResolvers()
    let calls = 0
    const running = gate.run(type, { ...bounds, text: 'owned only' }, exec, async (_args, signal) => {
      calls++; started.resolve(); return abortable(signal)
    })
    await started.promise
    local.emit(event, event === 'stopped' ? 'physical-hotkey' : undefined)
    await assert.rejects(running, /permission/)
    local.valid = true // Same numeric HWND/PID reused; no old authorization revival.
    await assert.rejects(gate.run(read, bounds, exec, () => { calls++ }), /No local window lease|terminal/)
    assert.equal(calls, 1)
    if (event === 'stopped' || event === 'unavailable') {
      await assert.rejects(gate.acquire(permission(), exec), /terminal.*remote reset/)
      for (const session of ['old', 'fresh']) await assert.rejects(gate.run(read, { ...bounds, session }, exec, () => {}), /terminal/)
    }
  })
}

test('native identity failure denies before dispatch and agent disposal revokes a pending request', async t => {
  const { local, gate } = context(t); local.approved = true
  await gate.acquire(permission(), exec)
  local.valid = false
  let calls = 0
  await assert.rejects(gate.run(read, bounds, exec, () => { calls++ }), /no longer valid/)
  assert.equal(calls, 0)
  local.request = signal => abortable(signal)
  const waiting = gate.acquire(permission(), exec)
  gate.revokeOwner(agent)
  await assert.rejects(waiting, /agent disposed/)
  assert.equal(gate.snapshot().state, 'idle')
})

test('stop while local approval is pending cannot produce a late lease', async t => {
  const { local, gate } = context(t), answer = Promise.withResolvers()
  local.request = () => answer.promise
  const pending = gate.acquire(permission(), exec)
  local.emit('stopped', 'physical-hotkey')
  answer.resolve({ approved: true, identity: 'late', expiresAt: Date.now() + 1000 })
  await assert.rejects(pending, /terminal/)
  assert.equal(gate.snapshot().state, 'stopped')
})
