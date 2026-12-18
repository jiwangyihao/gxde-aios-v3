import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawn, execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, symlinkSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { isolateStopState } from './private-stop-state.mjs'
import { Context } from '@deepseek-ai/cordis'
import Registry from '@deepseek-ai/dsh-computer-use'
import Tools from '@deepseek-ai/dsh-tools'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import * as plugin from '../index.mjs'
import { detectBridge, discoverBridges, bridgeConfiguration } from '../bridge.mjs'
import { NativeSession } from '../safety.mjs'
import { framePoint, captureForAgent } from '../image.mjs'

test('model pixels address the original window frame; stale IDs and borders reject', () => {
  const f={frameId:'current',width:64,height:32,rawWidth:256,rawHeight:128}
  assert.deepEqual(framePoint(f,'current',31,10),{x:126,y:42})
  for (const [id,x,y] of [['stale',0,0],['current',64,0],['current',0,-1]]) assert.throws(()=>framePoint(f,id,x,y))
})
test('missing attachment service rejects before reading native screen pixels',async () => {
  let reads=0
  await assert.rejects(captureForAgent({get:()=>undefined},{},async()=>{reads++}),/attachment store/)
  assert.equal(reads,0)
})
const helper = process.env.GXDE_TEST_HELPER
const isolated = () => {
  assert.equal(process.env.XDG_CURRENT_DESKTOP, 'GXDE-W5-TEST', 'Native integration must run inside the CTest private display and bus')
  assert.ok(helper)
}
test('real local Qt dialog denies by default; approved observation captures only the fixture',async () => {
  isolated()
  const run = promisify(execFile), x = (...args) => run('xdotool',args,{timeout:5000})
  const title='GXDE consent test window', fixture=spawn('xmessage',['-title',title,'-geometry','180x80+40+50','Private Xvfb content'],{stdio:'ignore'})
  const session=new NativeSession(helper)
  try {
    await x('search','--sync','--onlyvisible','--name','^'+title+'$')
    const {windows}=await session.call('list',{})
    const target=windows.find(w=>w.channel==='x11' && w.title===title)
    assert.ok(target,'private X11 target not found: '+JSON.stringify(windows))
    async function answer(key) {
      const pending=session.call('acquire',{windowId:target.id,level:'observe',ttlMs:10000}).catch(e=>e)
      const {stdout}=await x('search','--sync','--onlyvisible','--name','GXDE.*Local desktop permission')
      const dialog=stdout.trim().split(/\s+/).at(-1)
      await x('windowfocus','--sync',dialog,'key',key)
      return pending
    }
    const denied=await answer('Escape'); assert.equal(denied.code,'denied'); assert.equal(session.safety.snapshot().state,'idle')
    const {lease}=await answer('alt+y'); assert.ok(lease); assert.equal(session.safety.snapshot().level,'observe')
    const frame=await session.call('capture',{lease}); const png=Buffer.from(frame.data,'base64')
    const caps=await session.call('capabilities',{lease}); assert.equal(caps.channel,'x11'); assert.equal(caps.level,'observe')
    assert.deepEqual(caps.observations,['capture']); assert.deepEqual(caps.inputs,[])
    assert.equal(png.toString('ascii',1,4),'PNG'); assert.equal(png.readUInt32BE(16),frame.width); assert.equal(frame.width,180)
    await assert.rejects(session.call('clickPoint',{lease,x:5,y:5}),e=>e.code==='denied')
    await assert.rejects(session.call('release',{lease:lease+'-stale'}),e=>e.code==='denied')
    assert.equal((await session.call('capabilities',{lease})).level,'observe')
    await session.call('release',{lease}); assert.equal(session.safety.snapshot().state,'idle')
    await assert.rejects(session.call('release',{lease}),e=>e.code==='denied')
    await assert.rejects(session.call('capabilities',{lease}),e=>e.code==='denied')
  } finally { fixture.kill(); await session.stop() }
})
test('actual Cordis registry remains exclusive until desktop tools are disposed', async t => {
  isolated()
  isolateStopState(t)
  const ctx = new Context()
  const prompt = await ctx.plugin(SystemPrompt,{}); t.after(() => prompt.dispose())
  const toolService = await ctx.plugin(Tools,{}); t.after(() => toolService.dispose())
  const tools=ctx.tools
  const registry = await ctx.plugin(Registry); t.after(() => registry.dispose())
  const fiber = await ctx.plugin(plugin,{helperPath:helper}); t.after(() => fiber.dispose())
  assert.equal(ctx.computerUse.providerName,plugin.name)
  assert.throws(()=>ctx.computerUse.register(plugin.name),/already registered/)
  const safety=ctx.gxdeDesktopSafety, states=[]
  const off=safety.subscribe(v=>states.push(v.state))
  const list=tools.get('gxde_desktop_list'), exec={agent:{id:'local-a'}}
  await assert.rejects(list.execute({confirm:true},exec),/Invalid arguments/)
  const result=await list.execute({},exec); assert.ok(Array.isArray(result.windows))
  await assert.rejects(tools.get('gxde_desktop_inspect').execute({lease:'token-from-another-session'},exec),/different agent/)
  await Promise.all([safety.requestStop(),safety.requestStop()]); assert.deepEqual(states,['idle','stopped']); off()
  await assert.rejects(list.execute({},exec),/terminal/)
  await fiber.dispose(); assert.equal(tools.get('gxde_desktop_list'),undefined); assert.equal(ctx.computerUse.providerName,undefined)
  const release=ctx.computerUse.register('replacement'); assert.equal(ctx.computerUse.providerName,'replacement'); await release()
})
test('EOF/stop channel cannot become an input or a reset', async () => {
  isolated(); const session=new NativeSession(helper)
  try {
    await assert.rejects(session.call('capture',{lease:'bogus'}),e=>e.code==='denied')
    assert.equal(session.safety.snapshot().state,'idle')
    await session.stop(); assert.equal(session.safety.snapshot().state,'stopped')
    await assert.rejects(session.call('acquire',{windowId:'ax:0',ttlMs:100,level:'control'}),/terminal/)
  } finally { await session.stop() }
})
test('missing native helper never reports an active lease', async () => {
  const session=new NativeSession(); assert.equal(session.safety.snapshot().state,'unavailable')
  await assert.rejects(session.call('list',{}),/unavailable/)
})
test('ecosystem detection reads pinned metadata, does not execute bootstraps or imply permission', t => {
  const root=mkdtempSync(join(tmpdir(),'w5-bridge-'));t.after(()=>rmSync(root,{recursive:true,force:true}))
  const from=pathToFileURL(join(root,'host.cjs'))
  for (const [platform,arch,name,version] of [['win32','x64','dsh-computer-use-windows','0.2.1'],['darwin','arm64','dsh-codex-computer-use','0.1.0-experimental.5']]) {
    const req={from,platform,arch};assert.equal(detectBridge(req).state,'notInstalled')
    const dir=join(root,'node_modules',name);mkdirSync(dir,{recursive:true});const file=join(dir,'package.json')
    writeFileSync(file,JSON.stringify({name,version:'9.0.0'}));assert.equal(detectBridge(req).state,'versionMismatch')
    writeFileSync(file,JSON.stringify({name,version}))
    assert.equal(detectBridge(req).state,'invalidInstallation')
    writeFileSync(join(dir,'index.js'), 'throw Error("Discovery must not import the driver")')
    const d=detectBridge(req);assert.equal(d.state,'installedUnverified')
    for (const apps of [[], ['*'], ['.exe'], ['  ']]) assert.throws(()=>bridgeConfiguration(d,apps))
    const [{ insert: [row] }] = bridgeConfiguration(d,['Editor'])
    assert.equal(row.disabled,true)
    const config=row.config
    assert.deepEqual(config.allowedApps,['Editor']); if(platform==='darwin'){assert.equal(config.permissionMode,'prompt');assert.equal(config.autoSetup,false)}
    else assert.equal(config.requireApprovalForTyping,true)
  }
  assert.equal(detectBridge({platform:'linux',arch:'x64',from}).state,'notInstalled')
})

test('official providers win over community packages but cannot grant an app list or replace a private registry', t => {
  const root = mkdtempSync(join(tmpdir(), 'w5-ecosystem-'))
  t.after(() => rmSync(root, { recursive:true, force:true }))
  const from = pathToFileURL(join(root, 'host.cjs'))
  const registry = '@deepseek-ai/dsh-computer-use', version = '0.2.2-rc.1'
  function install(name, version, base = root) {
    const dir = join(base, 'node_modules', name)
    mkdirSync(dir, { recursive:true })
    writeFileSync(join(dir,'package.json'), JSON.stringify({ name, version, peerDependencies:{ [registry]:version } }))
    writeFileSync(join(dir,'index.js'), 'throw Error("Discovery must not import the driver")')
    if (name === registry) writeFileSync(join(dir,'brand.js'), 'throw Error("Discovery must not import brands")')
    return dir
  }
  mkdirSync(join(root,'node_modules','@deepseek-ai'), {recursive:true})
  const resolve = createRequire(import.meta.url).resolve
  for (const name of [registry,'@deepseek-ai/cordis'])
    symlinkSync(dirname(resolve(name + '/package.json')), join(root,'node_modules',name),'dir')
  for (const [platform, name, community, fallback] of [
    ['darwin', '@deepseek-ai/dsh-experimental-cua-macos', 'dsh-codex-computer-use', '0.1.0-experimental.5'],
    ['win32', '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native', 'dsh-computer-use-windows', '0.2.1'],
  ]) {
    install(community, fallback)
    const detect = arch => detectBridge({ platform, arch, from })
    install(name, '0.3.0-rc.1')
    assert.equal(detect('x64').state, 'versionMismatch')
    install(name, version)
    for (const arch of ['x64','arm64']) {
      const selected = detect(arch)
      assert.equal(selected.name, name)
      assert.equal(selected.gxdeWindowLease, false)
      assert.deepEqual(discoverBridges({platform,arch,from}).filter(row => row.state === 'installedUnverified').map(row => row.name),
        (platform === 'darwin' ? arch === 'arm64' : arch === 'x64') ? [name,community] : [name])
      assert.throws(() => bridgeConfiguration(selected, ['Editor']), /cannot enforce/)
      const [{ insert: [slot, driver] }] = bridgeConfiguration(selected)
      assert.equal(slot.name, registry)
      assert.equal(driver.name, platform === 'win32' ? 'gxde-dsh-windows-consent' : name)
      assert.equal(driver.disabled, true)
      if (platform === 'darwin') assert.equal(driver.config.agentPreset, 'ptc')
    }
    // Keep two installations distinct: Node caches resolved paths within an existing installation.
    const separate = join(root, platform)
    install(registry, version, separate)
    install(registry, version, install(name, version, separate))
    const duplicate = detectBridge({ platform, arch:'x64', from:pathToFileURL(join(separate,'host.cjs')) })
    assert.equal(duplicate.state, 'incompatibleRegistry')
    assert.throws(() => bridgeConfiguration(duplicate), /Incompatible/)
    assert.equal(detect('ia32').state, 'unsupported')
  }
})
