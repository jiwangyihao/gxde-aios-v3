// Test observer loaded by the installed Host CLI. No input, capture, stop or reset tool is called.
import assert from 'node:assert/strict'
import { access, readFile, readlink, realpath } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as pause } from 'node:timers/promises'

export const name = 'gxde-test-installed-safety-center'
export const inject = ['agents', 'tools', 'computerUse', 'gxdeDesktopSafety']
const prefix = 'N06-SAFETY '
const mark = (phase, data = {}) => console.log(prefix + JSON.stringify({phase, ...data}))
const runtime = '/installed', state = '/tmp/home/state', sync = '/tmp/witness'
async function until(read, description) {
  const end = Date.now() + 10000
  do { if (await read()) return; await pause(30) } while (Date.now() < end)
  throw Error(description)
}
async function journey(ctx, step) {
  assert.equal(process.env.HOME, '/tmp/home'); assert.equal(process.env.XDG_STATE_HOME, state)
  assert.equal(process.env.XDG_CURRENT_DESKTOP, 'labwc'); assert.equal(process.env.QT_QPA_PLATFORM, 'wayland')
  for (const ns of ['pid','net']) assert.notEqual(await readlink('/proc/self/ns/' + ns), process.env['N06_OUTER_' + ns.toUpperCase()])
  const m = JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json'), 'utf8'))
  assert.equal(await realpath(process.execPath), await realpath(join(runtime, m.node)))
  assert.equal(await realpath(process.argv[1]), await realpath(join(runtime, m.entry)))
  const binding = ctx.root.get('launchEnvironment')?.gxdeComputerUse
  assert.ok(Object.isFrozen(binding)); assert.equal(binding?.enabled, true)
  assert.equal(binding.helperPath, await realpath(join(runtime, m.computerUse.helper)))
  assert.equal(binding.helperSha256, m.computerUse.helperSha256)
  assert.equal(ctx.get('computerUse').providerName, 'gxde-computer-use-linux')
  const agents = ctx.get('agents'), tools = ctx.get('tools'), safety = ctx.get('gxdeDesktopSafety')
  const generation = process.env.N06_GENERATION
  assert.ok(['original','fresh'].includes(generation)); assert.equal(safety.snapshot().state, 'idle')
  assert.equal(tools.get('gxde_desktop_reset'), undefined)
  step.at = 'create-independent-agent'
  const handle = await agents.create({sessionId:`n06-safety-${generation}`, meta:{cwd:'/tmp/home'}}), agent = handle.agent
  let seq = 0
  async function call(method, args = {}) {
    assert.ok(['list','acquire','capabilities','inspect','release'].includes(method))
    const id = 'local-safety-' + ++seq
    const {results} = await agents.withInitiator(agent, () => tools.execute({agent, signal: AbortSignal.timeout(18000),
      calls:[{type:'tool-call', id, name:'gxde_desktop_' + method, arguments:JSON.stringify(args)}]}))
    assert.equal(results.length, 1); assert.equal(results[0].callId, id); return results[0].result
  }
  const accepted = r => { assert.equal(r.isError, false); return r.value }
  const denied = r => { assert.equal(r.isError, true); assert.ok(!Object.hasOwn(r, 'value')) }
  try {
    step.at = 'select-owned-window'; let target
    await until(async () => {
      const windows = accepted(await call('list')).windows
      const selected = windows.filter(w => w.channel === 'atspi' && w.title === 'W5 observation window')
      assert.ok(selected.length <= 1); target = selected[0]
      return target && windows.some(w => w.channel === 'atspi' && w.title === 'W5 sibling window')
    }, 'owned windows not registered')
    const request = {windowId:target.id, level:'observe', ttlMs:90000}
    async function grant(label, approve = true) {
      step.at = label; mark('consent', {label})
      const r = await call('acquire', request)
      if (!approve) { denied(r); assert.equal(safety.snapshot().state, 'idle'); mark('grant-denied'); return }
      const token = accepted(r)?.lease
      assert.ok(typeof token === 'string' && token.length > 0)
      const caps = accepted(await call('capabilities', {lease:token}))
      assert.equal(caps.channel, 'atspi'); assert.equal(caps.level, 'observe')
      assert.deepEqual(caps.inputs, []); assert.deepEqual(caps.observations, ['inspect'])
      const {nodes} = accepted(await call('inspect', {lease:token}))
      assert.ok(nodes.some(n => n.name === 'Batch waiting')); assert.ok(!nodes.some(n => n.name === 'Sibling-only marker'))
      assert.equal(safety.snapshot().state, 'active'); assert.ok(caps.expiresAt > Date.now())
      mark('owned-read', {label, channel:caps.channel, level:caps.level, inputs:caps.inputs, selectedMarker:true, siblingMarker:false})
      return {lease:token, expiresAt:caps.expiresAt}
    }
    async function release(g) {
      step.at = 'explicit-release'; accepted(await call('release', {lease:g.lease}))
      assert.equal(safety.snapshot().state, 'idle'); denied(await call('inspect', {lease:g.lease}))
      assert.ok(Date.now() < g.expiresAt); mark('released', {oldReadDenied:true, beforeExpiry:true})
    }
    if (generation === 'original') {
      const first = await grant('initial'); await release(first)
      const current = await grant('before-center-stop'); assert.notEqual(first.lease, current.lease)
      step.at = 'external-stop'; mark('press-stop'); await until(() => safety.snapshot().state === 'stopped', 'native stop event missing')
      assert.deepEqual(safety.snapshot(), {version:1,state:'stopped',level:null,expiresAt:null})
      denied(await call('inspect', {lease:current.lease})); assert.ok(Date.now() < current.expiresAt)
      step.at = 'local-reset'; mark('stopped', {oldReadDenied:true, beforeExpiry:true})
      await until(() => access(sync + '/reset-observed').then(() => true, () => false), 'reset UI not observed')
      assert.equal(safety.snapshot().state, 'stopped'); denied(await call('inspect', {lease:current.lease}))
      assert.ok(Date.now() < current.expiresAt); mark('after-reset', {oldReadDenied:true, originalHostStillStopped:true})
    } else {
      await grant('fresh-refuse', false); await release(await grant('fresh-allow'))
    }
  } finally { await handle.dispose() }
}
export function apply(ctx) {
  const step = {at:'installed-host-binding'}
  // Return control to the CLI so the stock profile finishes mounting. Emit only fixed facts, never tokens or raw tool results.
  void journey(ctx, step).then(() => mark('done'), e => mark('failed', {at:step.at, kind:e.name === 'AssertionError' ? 'assertion' : 'operation'}))
}
