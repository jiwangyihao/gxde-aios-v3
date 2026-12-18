import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'
import { boot } from '@deepseek-ai/dsh-app-boot'

// Runs ONLY against the separately launched, task-owned WinForms target.
// automatic never approves anything. owner requires real local clicks/physical keys.
const root = process.cwd(), mode = process.env.GXDE_WINCONSENT_MODE ?? 'automatic'
assert.equal(process.platform, 'win32')
assert.ok(['automatic', 'owner'].includes(mode))
const load = async file => JSON.parse((await readFile(join(root, file), 'utf8')).replace(/^\uFEFF/, ''))
const target = await load('owned-target.json')
assert.equal(target.pid, process.ppid)
assert.equal(target.task, 'R130-WinConsent-owned')
assert.equal(target.desktop, process.env.GXDE_WINCONSENT_DESKTOP)
const rows = []
async function record(phase, value = {}) {
  rows.push({ phase, ...value }); console.log(JSON.stringify(rows.at(-1)))
  await writeFile(join(root, 'observations.json'), JSON.stringify(rows, null, 2))
}
const ids = ['session','session-projection','llm','system-prompt','tools','tool-executor-native','agent','agent-loop','computer-use']
await writeFile(join(root, 'composition.json'), JSON.stringify([
  ...ids.map(id => ({ id, name: '@deepseek-ai/dsh-' + id })),
  { id: 'cua', name: './product/index.mjs' },
]))
let host, handle, sequence = 0
try {
  host = await boot('r130-winconsent', join(root, 'composition.json'), undefined, undefined, pathToFileURL(join(root, 'package.json')).href)
  const tools = host.get('tools'), agents = host.get('agents'), safety = host.get('gxdeWindowsSafety')
  assert.equal(host.get('computerUse').providerName, 'cua-driver-native')
  assert.ok(safety)
  handle = await agents.create({ sessionId: 'r130-winconsent', meta: { cwd: process.env.HOME } })
  const call = async (name, args) => {
    const { results } = await agents.withInitiator(handle.agent, () => tools.execute({ agent: handle.agent,
      signal: AbortSignal.timeout(40000), calls: [{ id: 'w' + ++sequence, type: 'tool-call', name,
        arguments: JSON.stringify(args) }] }))
    assert.equal(results.length, 1)
    return results[0].result
  }
  let bounded = { pid: target.pid, window_id: Number(target.window_id) }
  let inspectArgs = { ...bounded, include_screenshot: false, include_accessibility_tree: true, max_elements: 40, max_depth: 5 }
  const inspect = () => call('cua_driver_native__get_window_state', inspectArgs)
  const denied = async (name, args) => {
    const result = await call(name, args); assert.equal(result.isError, true); return result
  }
  assert.equal((await inspect()).isError, true)
  await denied('cua_driver_native__type_text', { ...bounded, text: 'MUST-NOT-APPEAR', delivery_mode: 'background' })
  for (const session of ['old', 'fresh']) await denied('cua_driver_native__start_session', { session })
  await record('default-deny-production', { actualProvider: 'cua-driver-native', safety: safety.snapshot(),
    localApprovalAutomated: false, osPermissionChanged: false, inputDispatched: false })
  const request = async (ttlMs, level = 'control') => {
    const result = await call('gxde_windows_request_permission', { ...bounded, ttlMs, level })
    await record('local-permission-request-result', { ttlMs, level, result, safety: safety.snapshot() })
    return result
  }
  if (mode === 'automatic') {
    await record('no-answer-awaiting-default-deny')
    assert.equal((await request(1000, 'observe')).isError, true)
    assert.deepEqual(safety.snapshot(), { state: 'idle', reason: 'revoked' }, 'Unavailable safety UI is not a default-deny dialog test')
    assert.equal((await inspect()).isError, true)
    await record('native-no-answer-denied', { safety: safety.snapshot() })
    // Destroying an unapproved request must never leave an approvable stale HWND.
    const pending = request(10000, 'observe')
    await delay(1000)
    await writeFile(join(root, 'recreate.request'), 'owned fixture only')
    assert.equal((await pending).isError, true)
    await delay(300)
    const replacement = await load('owned-target.json')
    assert.ok(replacement.generation > target.generation, 'Wait for the actual owned handle recreation')
    assert.deepEqual(safety.snapshot(), { state: 'idle', reason: 'destroyed' }, 'An unavailable channel is not a destruction observation')
    assert.equal((await inspect()).isError, true)
    await record('native-destroyed-request-denied', { oldWindow: bounded.window_id,
      replacementWindow: Number(replacement.window_id), safety: safety.snapshot() })
    await record('automatic-classification', { passed: true, ownerConsentObserved: false,
      grantedLeaseExpiryObserved: false, activeRevocationObserved: false, physicalEmergencyStopObserved: false })
  } else {
    await record('owner-step-1', { action: 'Click Allow this window once: OBSERVE, 2500 ms. Do not click Deny yet.' })
    assert.equal((await request(2500, 'observe')).isError, false)
    assert.equal((await inspect()).isError, false)
    await denied('cua_driver_native__type_text', { ...bounded, text: 'observe-must-not-type' })
    await delay(2700)
    assert.equal((await inspect()).isError, true)
    await record('owner-expiry-denied', { safety: safety.snapshot() })
    await record('owner-step-2', { action: 'Click Allow: OBSERVE, 10000 ms. The owned window will recreate itself; the old grant must not survive.' })
    assert.equal((await request(10000, 'observe')).isError, false)
    await writeFile(join(root, 'recreate.request'), 'owned fixture only')
    await delay(300)
    assert.equal((await inspect()).isError, true)
    assert.equal(safety.snapshot().reason, 'destroyed')
    const replacement = await load('owned-target.json')
    assert.ok(replacement.generation > target.generation)
    bounded = { pid: replacement.pid, window_id: Number(replacement.window_id) }
    inspectArgs = { ...inspectArgs, ...bounded }
    assert.equal((await inspect()).isError, true)
    await record('owner-recreated-window-denied', { replacement, safety: safety.snapshot() })
    await record('owner-step-3', { action: 'Click Allow: CONTROL, 15000 ms. Then click Deny / Revoke while text is arriving.' })
    assert.equal((await request(15000)).isError, false)
    assert.equal((await inspect()).isError, false)
    assert.equal((await load('fixture-state.json')).text, '', 'Owned fixture starts empty')
    const typing = await call('cua_driver_native__type_text', { ...bounded, text: 'REVOKE-'.repeat(15), delay_ms: 200, delivery_mode: 'background' })
    assert.equal(typing.isError, true)
    assert.equal(safety.snapshot().reason, 'revoked', 'Expiry is not active local revocation')
    await delay(200)
    const revoked = await load('fixture-state.json')
    assert.ok(revoked.text.length > 0 && revoked.text.length < 'REVOKE-'.repeat(15).length,
      'Revocation must interrupt actual partial delivery, not an unstarted or completed call')
    await delay(1200)
    assert.equal((await load('fixture-state.json')).text, revoked.text, 'No late delivery after local revoke')
    assert.equal((await inspect()).isError, true)
    await record('owner-revocation-denied', { safety: safety.snapshot(), targetAfter: await load('fixture-state.json') })
    await writeFile(join(root, 'clear.request'), 'owned fixture reset, not input proof')
    await delay(200)
    assert.equal((await load('fixture-state.json')).text, '')
    await record('owner-step-4', { action: 'Click Allow: CONTROL, 15000 ms. Physically press Ctrl+Alt+Shift+Escape while text is arriving. No injected key.' })
    assert.equal((await request(15000)).isError, false)
    assert.equal((await inspect()).isError, false)
    const stopping = await call('cua_driver_native__type_text', { ...bounded, text: 'STOP-'.repeat(20), delay_ms: 200, delivery_mode: 'background' })
    assert.equal(stopping.isError, true)
    assert.deepEqual(safety.snapshot(), { state: 'stopped', source: 'physical-hotkey' })
    const first = await load('fixture-state.json')
    assert.ok(first.text.length > 0 && first.text.length < 'STOP-'.repeat(20).length,
      'Physical stop must interrupt actual partial delivery, not an unstarted or completed call')
    await delay(1200)
    const later = await load('fixture-state.json')
    assert.equal(later.text, first.text, 'No late delivery after physical stop')
    assert.equal((await inspect()).isError, true)
    await denied('cua_driver_native__start_session', { session: 'fresh-after-stop' })
    assert.equal((await request(1000)).isError, true)
    await record('owner-physical-stop-quiescent', { first, later, safety: safety.snapshot(),
      sessionEndUsedAsStop: false, processKilledAsStop: false, physicalInputInjected: false })
    await record('owner-classification', { passed: true, ownerConsentObserved: true,
      grantedLeaseExpiryObserved: true, activeRevocationObserved: true, physicalEmergencyStopObserved: true })
  }
} catch (error) {
  await record('failed', { name: error.name, message: error.message, stack: error.stack })
  process.exitCode = 1
} finally {
  await handle?.dispose()
  await host?.fiber.dispose()
}
