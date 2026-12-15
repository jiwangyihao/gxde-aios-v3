// Run through installed-host.sh only: never operate on a login display or a user's state.
import assert from 'node:assert/strict'
import { execFile, spawn } from 'node:child_process'
import { channel } from 'node:diagnostics_channel'
import { once } from 'node:events'
import { lstat, mkdir, mkdtemp, readFile, readlink, realpath, stat, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { pathToFileURL } from 'node:url'
import { promisify } from 'node:util'
import { assertBundlePlatform, boot, initProfile, loadProfileDirectory } from '@deepseek-ai/dsh-app-boot'
import { LlmAdapter } from '@deepseek-ai/dsh-llm'
import { discoverBridges, selectBridge } from 'gxde-dsh-computer-use/bridge'

const run = promisify(execFile), req = createRequire(import.meta.url)
const pkg = 'gxde-dsh-computer-use', provider = 'gxde-computer-use-linux'
const helper = '/opt/gxde/bin/gxde-computer-use', anchor = '/host/package.json'
const core = ['session','session-projection','llm','system-prompt','tools','tool-executor-native','agent','agent-loop']
const env = process.env
for (const [ns, outer] of [['pid',env.W5_PARENT_PIDNS],['net',env.W5_PARENT_NET]]) {
  assert.ok(outer); assert.notEqual(await readlink('/proc/self/ns/' + ns), outer)
}
assert.equal(env.HOME, '/tmp/home'); assert.equal(env.DISPLAY, ':93'); assert.equal(env.XDG_CURRENT_DESKTOP, 'GXDE-W3-N06')
assert.equal(await realpath('/proc/self/exe'), await realpath('/runtime/node_modules/node/bin/node'))
assert.match(env.DBUS_SESSION_BUS_ADDRESS, /^unix:/)
const root = await realpath('/host/node_modules/' + pkg), manifest = req(pkg + '/package.json')
assert.equal(req('@deepseek-ai/cordis/package.json').version, '4.1.0')
assert.equal(req('@deepseek-ai/dsh-computer-use/package.json').version, '0.2.2-rc.1')
assert.ok((await lstat(join(root, manifest.exports['./safety'].types))).isFile())
assert.throws(() => assertBundlePlatform(manifest.dsh.bundle.platforms, 'darwin'))
await mkdir(env.DSH_HOME, {mode:0o700})
env.XDG_STATE_HOME = await mkdtemp(join(env.HOME, 'active-state-'))

async function withHost(selected, overrides, use) {
  const dir = await mkdtemp(join(env.DSH_HOME, 'profile-'))
  initProfile(dir, selected ? [pkg] : [])
  const profile = loadProfileDirectory('n06', dir, anchor)
  assert.deepEqual(profile.skippedBundles, [])
  assert.deepEqual(profile.layers.map(l => l.packageName), selected ? [pkg] : [])
  if (selected) {
    const [layer] = profile.layers
    assert.equal(await realpath(layer.packageDir), root)
    assert.deepEqual(layer.patchPaths, [req.resolve(pkg + '/cordis.patch.yml')])
  }
  const base = join(dir, 'root.json')
  await writeFile(base, JSON.stringify(core.map(id => ({id, name:'@deepseek-ai/dsh-' + id}))), {flag:'wx'})
  const patches = profile.layers.flatMap(l => l.patches).concat(overrides)
  const host = await boot('n06', base, patches, undefined, pathToFileURL(anchor).href)
  const tools = host.get('tools'), registry = host.get('computerUse')
  try { await use(host, tools, registry) }
  finally { await host.fiber.dispose() }
  if (registry) assert.equal(registry.providerName, undefined)
  assert.equal(tools.get('gxde_desktop_list'), undefined)
}
const config = helperPath => [{id:provider, config:{helperPath}}]
async function withAgent(host, use, agentOptions) {
  const agents = host.get('agents'), tools = host.get('tools')
  const handle = await agents.create({meta:{cwd:env.HOME},agentOptions}), agent = handle.agent
  let seq = 0
  const call = async (method, args={}) => {
    const id = 'local-n06-' + ++seq
    const {results} = await agents.withInitiator(agent, () => tools.execute({agent,signal:AbortSignal.timeout(15000),
      calls:[{id,type:'tool-call',name:'gxde_desktop_' + method,arguments:JSON.stringify(args)}]}))
    assert.equal(results.length,1); assert.equal(results[0].callId,id)
    return results[0].result
  }
  try { return await use(call, agent) } finally { await handle.dispose() }
}
function accepted(result) { assert.equal(result.isError,false,result.error?.message); return result.value }
function refused(result) { assert.equal(result.isError,true); assert.equal(Object.hasOwn(result,'value'),false) }
async function until(read, matches, name) {
  const end = Date.now()+5000
  do { const value=await read(); if (matches(value)) return value; await delay(30) } while (Date.now()<end)
  throw Error('Timed out: '+name)
}
const x = (...args) => run('xdotool',args,{timeout:5000})
async function consentDialog() {
  const ids = (await x('search','--sync','--onlyvisible','--name','^GXDE .*Local desktop permission$')).stdout.trim().split(/\s+/)
  assert.equal(ids.length,1)
  const pid=(await x('getwindowpid',ids[0])).stdout.trim()
  const [actual,installed]=await Promise.all([stat('/proc/'+pid+'/exe'),stat(helper)])
  assert.ok(actual.ino===installed.ino && actual.dev===installed.dev,'unexpected dialog owner')
  return ids[0]
}
async function answer(operation,key) {
  const dialog = await consentDialog()
  await x('windowfocus','--sync',dialog,'key',key)
  return operation
}
async function helperCount() {
  const children=(await readFile('/proc/self/task/'+process.pid+'/children','utf8')).trim().split(/\s+/).filter(Boolean)
  const executables=await Promise.all(children.map(pid=>realpath('/proc/'+pid+'/exe').catch(()=>null)))
  return executables.filter(f=>f===helper).length
}
const usable = (host,tools,registry) => {
  assert.equal(registry.providerName,provider)
  assert.ok(tools.get('gxde_desktop_list')); assert.equal(tools.get('gxde_desktop_reset'),undefined)
  assert.ok(host.get('gxdeDesktopSafety'))
}
const unavailable = (_host,tools,registry) => {
  assert.equal(registry?.providerName,undefined); assert.equal(tools.get('gxde_desktop_list'),undefined)
}
async function stopDuringUnload({ warm = false, fail = false } = {}) {
  env.XDG_STATE_HOME = fail ? '/host/package.json' : await mkdtemp(join(env.HOME, 'stop-unload-'))
  await withHost(false, [{insert:[{id:'computer-use', name:'@deepseek-ai/dsh-computer-use'}]}], async (host, tools, registry) => {
    const plugin = await import('gxde-dsh-computer-use')
    const mount = await host.plugin(plugin, {helperPath:helper})
    const safety = host.get('gxdeDesktopSafety'), list = tools.get('gxde_desktop_list')
    await withAgent(host, async (call, agent) => {
      if (warm) accepted(await call('list'))
      assert.equal(await helperCount(), warm ? 1 : 0)
      const children = [], order = []
      const created = ({process}) => children.push(process)
      const processes = channel('child_process')
      processes.subscribe(created)
      try {
        const stop = safety.requestStop()
        const result = stop.then(() => { order.push('stopped') }, error => { order.push('failed'); return error })
        const closing = mount.dispose().then(() => { order.push('disposed') })
        assert.equal(safety.requestStop(), stop)
        assert.equal(safety.snapshot().state, 'stopped')
        // Drain Cordis promise jobs before libuv can deliver the real --stop exit.
        // No sleep, synthetic process, or change to native stop persistence.
        await new Promise(resolve => process.nextTick(resolve))
        assert.equal(tools.get('gxde_desktop_list'), undefined)
        assert.deepEqual(children.map(child => child.spawnargs), [[helper, '--stop']])
        assert.equal(children[0].exitCode, null)
        assert.deepEqual(order, [])
        assert.equal(registry.providerName, provider)
        assert.throws(() => registry.register('replacement'), /already registered/)
        await assert.rejects(list.execute({}, {agent}), /terminal/)
        const [failure] = await Promise.all([result, closing])
        if (fail) assert.match(failure.message, /not confirmed/)
        else assert.equal(failure, undefined)
        assert.deepEqual(order, [fail ? 'failed' : 'stopped', 'disposed'])
        assert.equal(children[0].exitCode, fail ? 1 : 0)
        assert.equal(await helperCount(), 0)
        unavailable(host, tools, registry)
        const release = registry.register('replacement')
        assert.equal(registry.providerName, 'replacement')
        assert.equal(safety.requestStop(), stop)
        await release()
        const next = await host.plugin(plugin, {helperPath:helper})
        usable(host, tools, registry)
        const retired = host.get('gxdeDesktopSafety')
        await next.dispose()
        await assert.rejects(retired.requestStop(), /disposed/)
        assert.equal(children.length, 1)
        console.log(`Concurrent ${warm ? 'supervised' : 'idle'} stop: one --stop, slot held until ${order.join(' -> ')}, replacement and remount succeeded`)
      } finally { processes.unsubscribe(created) }
    })
  })
}

await withHost(false,[],unavailable)
await withHost(true,config('gxde-computer-use'),unavailable)
await withHost(true,config('/missing/gxde-computer-use'),unavailable)
await withHost(true,config('/opt/gxde/bin'),unavailable)
await withHost(true,config('/host/package.json'),unavailable)
console.log('Unselected, relative, absent, directory and non-executable: no provider slot or tools')

const window=spawn('/fixture/window',['--fixture'],{stdio:['pipe','pipe','inherit']})
const exited=once(window,'close'), lines=createInterface({input:window.stdout})[Symbol.asyncIterator]()
const counts=async()=>{window.stdin.write('r');const line=(await lines.next()).value;assert.match(line,/^\d+ \d+$/);return line.split(' ').map(Number)}
try {
  assert.equal((await lines.next()).value,'ready')
  const [local] = discoverBridges({from:anchor})
  assert.equal(local.name, pkg)
  assert.equal(local.enabled, false)
  assert.equal(await helperCount(), 0)
  const selection = selectBridge(pkg, {from:anchor, helperPath:helper})
  await withHost(false, selection, async (host, tools, registry) => {
    usable(host, tools, registry)
    assert.equal(await helperCount(), 1)
    assert.equal(host.get('gxdeDesktopSafety').snapshot().state, 'idle')
    assert.throws(() => registry.register('other'), /already registered/)
    await withAgent(host, async call => {
      const {windows} = accepted(await call('list'))
      assert.ok(windows.some(w => w.title === 'W5 observation window'))
      refused(await call('inspect', {lease:'not-granted'}))
    })
    assert.equal(await helperCount(), 1)
  })
  assert.equal(await helperCount(), 0)
  console.log('Explicit installed selection: one live helper, owned window listed without a lease, inspection denied, slot released')
  await withHost(false, [{insert:[
    {id:'computer-use',name:'@deepseek-ai/dsh-computer-use'},
    {id:'attachment-local',name:'@deepseek-ai/dsh-attachment-local'},
  ]}], async (host, tools, registry) => {
    const mount = await host.plugin(await import('gxde-dsh-computer-use'), {helperPath:helper})
    const safety = host.get('gxdeDesktopSafety')
    const entered = Promise.withResolvers(), resume = Promise.withResolvers()
    const route = {provider:'local-fixture', model:'image'}
    let pause = false
    // A local catalog only. No provider request or account is involved in screenshot admission.
    class FixtureCatalog extends LlmAdapter {
      async resolveModel(provider, id, signal) {
        if (pause) { entered.resolve(signal); await resume.promise }
        return {provider, id, name:id, inputModalities:['image']}
      }
    }
    host.get('llm').registerAdapter([route.provider], new FixtureCatalog())
    const select = async call => {
      const {windows} = accepted(await call('list'))
      const target = windows.find(w => w.channel === 'x11' && w.title === 'W5 observation window')
      assert.ok(target)
      return accepted(await answer(call('acquire', {windowId:target.id, level:'observe', ttlMs:30000}), 'alt+y'))
    }
    await withAgent(host, async call => {
      const {lease} = await select(call)
      const frame = accepted(await call('capture', {lease}))
      assert.ok(frame.width > 0 && frame.height > 0 && frame.frameId && frame.attachment)
      assert.equal(Object.hasOwn(frame, 'data'), false)
    }, route)
    await until(() => safety.snapshot().state, state => state === 'idle', 'disposed agent lease cleanup')
    await withAgent(host, async call => {
      const {lease} = await select(call)
      pause = true
      const capture = call('capture', {lease})
      const signal = await Promise.race([entered.promise, capture.then(() => assert.fail('catalog lookup was not entered'))])
      const closing = mount.dispose()
      try {
        await until(() => signal.aborted, Boolean, 'cancel image admission')
        await until(helperCount, n => n === 0, 'native shutdown')
        assert.equal(registry.providerName, provider)
        assert.throws(() => registry.register('replacement'), /already registered/)
      } finally { resume.resolve() }
      refused(await capture)
      await closing
      unavailable(host, tools, registry)
    }, route)
    console.log('Owned X11 image admitted locally; Agent disposal revoked the lease; unload drained the next capture before slot release')
  })
  await withHost(true,config(helper),async (host,tools,registry)=>{
    usable(host,tools,registry); assert.equal(await helperCount(),0)
    await withAgent(host,async call=>{assert.ok(Array.isArray(accepted(await call('list')).windows))})
    assert.equal(await helperCount(),1)
  })
  assert.equal(await helperCount(),0)
  console.log('Selected installed bundle: one supervised child on demand, normal unload releases child and slot')
  await withHost(true,config(helper),async (host,tools,registry)=>{
    usable(host,tools,registry)
    await withAgent(host,async call=>{
      const windows=await until(async()=>accepted(await call('list')).windows,
        ws=>['W5 observation window','W5 sibling window'].every(title=>ws.some(w=>w.channel==='atspi'&&w.title===title)),'owned windows')
      const targets=windows.filter(w=>w.channel==='atspi'&&w.title==='W5 observation window');assert.equal(targets.length,1)
      const request={windowId:targets[0].id,level:'control',ttlMs:30000}
      refused(await answer(call('acquire',request),'Escape'));assert.deepEqual(await counts(),[0,0])
      const {lease}=accepted(await answer(call('acquire',request),'alt+y')); assert.ok(typeof lease==='string'&&lease.length>0)
      const inspect=async()=>{
        const {nodes}=accepted(await call('inspect',{lease}))
        assert.ok(nodes.some(n=>n.name==='Batch waiting'));assert.ok(!nodes.some(n=>n.name==='Sibling-only marker'))
        const matches=nodes.filter(n=>n.name==='Review batch'&&n.actionable);assert.equal(matches.length,1);return matches[0].id
      }
      const click=async()=>call('click_element',{lease,node:await inspect()})
      assert.deepEqual(accepted(await answer(click(),'alt+y')),{dispatched:true,verified:false})
      assert.deepEqual(await until(counts,([a])=>a===1,'target button receipt'),[1,0])
      const waiting=click(); await consentDialog(); assert.deepEqual(await counts(),[1,0])
      const safety=host.get('gxdeDesktopSafety'),stop=safety.requestStop()
      assert.equal(safety.snapshot().state,'stopped');await Promise.all([stop,safety.requestStop()])
      refused(await waiting);refused(await call('inspect',{lease}));refused(await call('acquire',request))
      assert.equal(await helperCount(),0); assert.deepEqual(await counts(),[1,0])
      console.log('Local No: 0/0; confirmed control plus confirmed button: 1/0; stop during second confirmation: refused, still 1/0')
    })
  })
  async function coldRefusal() {
    await withHost(true,config(helper),async (host,tools,registry)=>{
      usable(host,tools,registry)
      await withAgent(host,async call=>{refused(await call('list'));refused(await call('list'))})
      assert.equal(host.get('gxdeDesktopSafety').snapshot().state,'stopped')
      assert.equal(await helperCount(),0);assert.deepEqual(await counts(),[1,0])
    })
  }
  await coldRefusal()
  await withHost(false, selection, (host, tools, registry) => {
    unavailable(host, tools, registry)
    assert.equal(host.get('gxdeDesktopSafety'), undefined)
  })
  assert.equal(await helperCount(), 0)
  console.log('Stopped native backend: explicit selection left no tools, service, child or registration')
  env.XDG_STATE_HOME=await mkdtemp(join(env.HOME,'idle-stop-'))
  await withHost(true,config(helper),async(host,tools,registry)=>{
    usable(host,tools,registry); assert.equal(await helperCount(),0)
    await host.get('gxdeDesktopSafety').requestStop(); assert.equal(await helperCount(),0)
  })
  await coldRefusal()
  await stopDuringUnload()
  await coldRefusal()
  await stopDuringUnload({warm:true})
  await coldRefusal()
  await stopDuringUnload({fail:true})
  env.XDG_STATE_HOME='/host/package.json'
  await withHost(true,config(helper),async host=>{
    const safety=host.get('gxdeDesktopSafety')
    await assert.rejects(safety.requestStop(),/not confirmed/);assert.equal(safety.snapshot().state,'stopped')
  })
  console.log('Cold helper refused after active and idle stops; failed persistence rejected; target/sibling counters unchanged')
} finally {
  window.stdin.end();assert.deepEqual(await exited,[0,null])
}
