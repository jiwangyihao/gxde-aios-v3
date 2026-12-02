// One private DSH host. Neither the local Agent's tool arguments/results nor window data are logged.
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, readFile, readlink, stat, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { dirname, relative } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { pathToFileURL } from 'node:url'

const env = process.env, requireHost = createRequire('/host/package.json')
const requireW5 = createRequire('/host/w5-provider/package.json')
const sameKeys = (record, keys) => record && Object.keys(record).sort().join(',') === [...keys].sort().join(',')
class EvidenceError extends Error {}
function need(ok, reason) { if (!ok) throw new EvidenceError(reason) }
async function owned(pid, path) {
  try {
    const [a, b] = await Promise.all([stat('/proc/' + pid + '/exe'), stat(path)])
    return a.dev === b.dev && a.ino === b.ino
  } catch (error) { if (error.code === 'ENOENT') return false; throw error }
}
async function nativeChildren() {
  const s = await readFile('/proc/self/task/' + process.pid + '/children', 'utf8')
  const list = []
  for (const id of s.trim().split(/\s+/).filter(Boolean)) if (await owned(id, '/w5/n06-helper')) list.push(id)
  return list
}
function sanitized(s) {
  return sameKeys(s, ['availability', 'reason', 'safety', 'stopRequest', 'capabilities', 'authority', 'pairingIsPermission']) &&
    sameKeys(s.safety, ['version', 'state', 'level', 'expiresAt']) && s.safety.version === 1 &&
    sameKeys(s.capabilities, ['readSafety', 'requestStop', 'grantLease', 'executeInput', 'approveInput', 'resetStop']) &&
    s.authority === 'w5-local-native-gui' && s.pairingIsPermission === false && s.capabilities.readSafety === true &&
    s.capabilities.grantLease === false && s.capabilities.executeInput === false &&
    s.capabilities.approveInput === false && s.capabilities.resetStop === false
}
let stage = 'sandbox', host, handle, window, windowExit, unsubscribe
async function verify() {
  need(env.HOME === '/tmp/home' && env.DSH_HOME === '/tmp/home/dsh' && env.DISPLAY === ':93' &&
    env.XDG_RUNTIME_DIR === '/run/w5' && env.XDG_CURRENT_DESKTOP === 'W5-N06' && env.QT_QPA_PLATFORM === 'xcb' &&
    env.DBUS_SESSION_BUS_ADDRESS?.startsWith('unix:') && env.W5_PARENT_NET && env.W5_PARENT_PIDNS &&
    await readlink('/proc/self/ns/net') !== env.W5_PARENT_NET && await readlink('/proc/self/ns/pid') !== env.W5_PARENT_PIDNS &&
    await owned(process.pid, '/host/node_modules/node/bin/node'), 'private-launch-required')
  stage = 'official-app-boot'
  await mkdir(env.DSH_HOME, {mode: 0o700})
  const config = env.DSH_HOME + '/n06.json', entry = (id, path) => ({id, name: relative(dirname(config), path)})
  // Official core services only: no model adapter, no web frontend, no persistent tool log or remote plugin.
  const profile = ['session', 'session-projection', 'llm', 'system-prompt', 'tools', 'tool-executor-native', 'agent', 'agent-loop']
    .map(id => entry(id, requireHost.resolve('@deepseek-ai/dsh-' + id)))
  profile.push(entry('computer-use', requireW5.resolve('@deepseek-ai/dsh-computer-use')),
    entry('desktop-control', requireHost.resolve('gxde-plugin-desktop-control')))
  await writeFile(config, JSON.stringify(profile), {flag: 'wx', mode: 0o600})
  const {boot} = await import(pathToFileURL(requireHost.resolve('@deepseek-ai/dsh-app-boot')))
  host = await boot('w5-n06', config)
  const control = host.get('gxdeDesktopControl'), registry = host.get('computerUse')
  const agents = host.get('agents'), tools = host.get('tools')
  need(control && registry && agents && tools && host.get('agentLoop'), 'required-services-not-loaded')
  need(!host.get('gxdeDesktopSafety') && registry.providerName === undefined, 'unexpected-ambient-provider')
  let frames = [], invalid = false, terminal = false
  unsubscribe = control.subscribe(s => {
    if (!sanitized(s) || (terminal && !['stopped','unavailable'].includes(s.safety.state))) { invalid = true; return }
    terminal ||= s.safety.state === 'stopped'
    frames.push([s.safety.state, s.safety.level, s.stopRequest])
  })
  const current = (state, level) => {
    const s = control.snapshot()
    need(!invalid && sanitized(s) && s.safety.state === state && s.safety.level === level &&
      (state === 'active' ? Number.isSafeInteger(s.safety.expiresAt) && Date.now() < s.safety.expiresAt : s.safety.expiresAt === null),
      'invalid-consumer-snapshot')
    return s
  }
  stage = 'missing-service'
  const missing = current('unavailable', null), noStop = await control.requestStop()
  need(missing.availability === 'unavailable' && missing.reason === 'service-missing' && !missing.capabilities.requestStop &&
    noStop.status === 'unavailable' && noStop.reason === 'service-unavailable' && frames[0]?.[0] === 'unavailable', 'missing-advertised-authority')
  console.log('W3 service-missing: unavailable/null; local stop unavailable; no grant or input capability')
  stage = 'attach-w5'
  const plugin = await import('/host/w5-provider/index.mjs')
  await host.plugin(plugin, {helperPath: '/w5/n06-helper'})
  need(registry.providerName === plugin.name && current('idle', null).availability === 'available' &&
    (await nativeChildren()).length === 0, 'provider-not-idle')
  console.log('W5 provider mounted once; W3 subscription: idle/null')
  stage = 'create-agent'
  handle = await agents.create({sessionId: 'n06-owned-agent', meta: {cwd: env.HOME}})
  const agent = handle.agent, signal = AbortSignal.timeout(17000)
  let seq = 0
  // An out-of-turn batch on the native DSH executor. No model request, approval shortcut, or log:{turn,step}.
  const call = async (method, args) => {
    need(['list', 'acquire', 'inspect'].includes(method), 'operation-out-of-scope')
    const id = 'n06-local-' + (++seq)
    const batch = await agents.withInitiator(agent, () => tools.execute({agent, signal,
      calls: [{id, type: 'tool-call', name: 'gxde_desktop_' + method, arguments: JSON.stringify(args)}]}))
    need(batch.results.length === 1 && batch.results[0].callId === id, 'unmatched-tool-result')
    return batch.results[0].result
  }
  stage = 'owned-fixture'
  window = spawn('/w5/observation', ['--fixture'], {stdio: ['pipe','pipe','ignore']})
  windowExit = once(window, 'close').catch(() => [-1, 'error'])
  const [ready] = await once(window.stdout, 'data', {signal: AbortSignal.timeout(4000)})
  need(ready.toString().trim() === 'ready' && await owned(window.pid, '/w5/observation'), 'fixture-not-ready')
  stage = 'native-atspi-list'
  const until = Date.now() + 5000
  let target
  do {
    const r = await call('list', {})
    need(r.isError === false && Array.isArray(r.value?.windows), 'native-list-rejected')
    const matching = r.value.windows.filter(w => w.channel === 'atspi' && w.title === 'W5 observation window')
    need(matching.length <= 1, 'ambiguous-owned-target'); target = matching[0]
    if (!target) await delay(50)
  } while (!target && Date.now() < until)
  need(target && target.id, 'owned-target-missing')
  const helpers = await nativeChildren()
  need(helpers.length === 1, 'expected-one-supervised-helper')
  stage = 'local-observe-consent'
  const grant = await call('acquire', {windowId: target.id, level: 'observe', ttlMs: 30000})
  need(grant.isError === false && typeof grant.value?.lease === 'string' && grant.value.lease.length > 0, 'local-grant-refused')
  const lease = grant.value.lease, active = current('active', 'observe')
  need(active.availability === 'available' && active.capabilities.requestStop && active.stopRequest === 'idle' &&
    frames.some(([s,l]) => s === 'active' && l === 'observe'), 'missing-read-only-notification')
  stage = 'authorized-read'
  const before = await call('inspect', {lease})
  need(before.isError === false && Array.isArray(before.value?.nodes) &&
    before.value.nodes.some(n => n.name === 'Batch waiting') && !before.value.nodes.some(n => n.name === 'Sibling-only marker'), 'owned-read-not-proven')
  console.log('W3 active/observe with future expiry; same local DSH agent read only the selected fixture before stop')
  stage = 'consumer-stop'
  const result = await control.requestStop(), stopped = current('stopped', null)
  need(result.status === 'completed' && result.reason === 'native-stopped' && stopped.stopRequest === 'completed' &&
    terminal && frames.some(([s,l,phase]) => s === 'stopped' && l === null && phase === 'completed') &&
    !(await owned(helpers[0], '/w5/n06-helper')) && (await nativeChildren()).length === 0, 'stop-not-terminal')
  stage = 'old-lease-refusal'
  for (let n = 0; n !== 2; ++n) {
    const refused = await call('inspect', {lease})
    need(refused.isError === true && !Object.hasOwn(refused, 'value') &&
      refused.error?.message === 'Native desktop session is terminal' &&
      refused.content.every(b => b.type === 'text' && b.text.includes(refused.error.message)), 'wrong-refusal-or-content-returned')
  }
  current('stopped', null)
  need(Date.now() < active.safety.expiresAt && window.exitCode === null && await owned(window.pid, '/w5/observation') &&
    (await nativeChildren()).length === 0 && !invalid, 'expiry-target-loss-or-reactivation')
  console.log('W3 requestStop: completed/native-stopped; helper exited; stopped/null. Two same-agent old-lease reads rejected as terminal, no successful value; target alive and lease not expired')
}
try { await verify() }
catch (e) {
  // Never expose the text of framework errors, tool results, windows, or opaque credentials.
  console.error('N06 FAIL:', stage, e instanceof EvidenceError ? e.message : 'unexpected runtime failure')
  process.exitCode = 1
} finally {
  try {
    unsubscribe?.()
    if (handle) await handle.dispose()
    if (host) await host.fiber.dispose()
    if (window) {
      window.stdin.end()
      const [code, signum] = await windowExit
      need(code === 0 && signum === null, 'fixture-exit-abnormal')
    }
  } catch { console.error('N06 FAIL: fixture teardown'); process.exitCode = 1 }
}
