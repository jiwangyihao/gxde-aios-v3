import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawn, execFile } from 'node:child_process'
import { once } from 'node:events'
import { readlinkSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { setTimeout as delay } from 'node:timers/promises'
import { promisify } from 'node:util'
import { isolateStopState } from './private-stop-state.mjs'
import { Context } from '@deepseek-ai/cordis'
import Registry from '@deepseek-ai/dsh-computer-use'
import Tools from '@deepseek-ai/dsh-tools'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import * as provider from '../index.mjs'

const helper = '/w5/helper', title = 'W5 observation window', sibling = 'W5 sibling window'
const x = (...args) => promisify(execFile)('xdotool', args, { timeout: 4500 })
const settled = p => p.then(value => ({value}), error => ({error}))
const valueOf = result => { if (result.error) throw result.error; return result.value }

async function until(read, matches, description, ms = 4000) {
  const deadline = performance.now() + ms
  let last
  do {
    last = await read()
    if (matches(last)) return last
    await delay(15)
  } while (performance.now() < deadline)
  throw Error(`Timed out waiting for ${description}: ${JSON.stringify(last)}`)
}
async function windows(t) {
  assert.equal(process.env.DISPLAY, ':93')
  assert.equal(process.env.HOME, '/tmp/home')
  for (const [ns,variable] of [['net','W5_PARENT_NET'],['pid','W5_PARENT_PIDNS']]) {
    assert.ok(process.env[variable]); assert.notEqual(readlinkSync(`/proc/self/ns/${ns}`),process.env[variable])
  }
  const child = spawn('/w5/observation', ['--fixture'], {stdio:['pipe','pipe','inherit']})
  const exited = once(child,'close'), lines = createInterface({input:child.stdout})[Symbol.asyncIterator]()
  t.after(async () => { child.stdin.end(); await exited })
  assert.equal((await lines.next()).value,'ready')
  return async () => {
    child.stdin.write('r')
    const {value} = await lines.next()
    assert.match(value,/^\d+ \d+$/)
    return value.split(' ').map(Number)
  }
}
async function dialog() {
  const {stdout} = await x('search','--sync','--onlyvisible','--name','^GXDE .*Local desktop permission$')
  const ids = stdout.trim().split(/\s+/); assert.equal(ids.length,1)
  const pid = (await x('getwindowpid',ids[0])).stdout.trim()
  assert.equal(readlinkSync(`/proc/${pid}/exe`),helper)
  return ids[0]
}
async function answer(promise, key) {
  const result = settled(promise), xid = await dialog()
  await x('windowfocus','--sync',xid,'key',key)
  return valueOf(await result)
}
async function target(list) {
  const {windows} = await until(list, r => [title,sibling].every(n => r.windows.some(w => w.channel === 'atspi' && w.title === n)), 'two private AT-SPI windows')
  const chosen = windows.filter(w => w.channel==='atspi' && w.title===title)
  assert.equal(chosen.length,1); return chosen[0].id
}
function button({nodes}) {
  assert.ok(!nodes.some(n => n.name === 'Sibling-only marker'))
  const matches=nodes.filter(n => n.name === 'Review batch' && n.actionable)
  assert.equal(matches.length,1); return matches[0].id
}

test('official tools: window grants, expiry, unload and persistent emergency stop', { timeout: 28000 }, async t => {
  const receipts=await windows(t), ctx=new Context()
  isolateStopState(t)
  const prompt=await ctx.plugin(SystemPrompt,{}), tools=await ctx.plugin(Tools,{}), registry=await ctx.plugin(Registry)
  let mount=await ctx.plugin(provider,{helperPath:helper})
  t.after(async () => { await mount.dispose(); await registry.dispose(); await tools.dispose(); await prompt.dispose() })
  const exec={agent:{id:'private-window-owner'},signal:new AbortController().signal}
  const call=(method,args={}) => ctx.tools.executable('gxde_desktop_'+method).execute(args,exec)
  assert.equal(ctx.computerUse.providerName,provider.name)
  assert.throws(() => ctx.computerUse.register('second-provider'),/already registered/)
  let id=await target(() => call('list'))
  const acquire=(level,ttlMs) => call('acquire',{windowId:id,level,ttlMs})
  const inspect=lease => call('inspect',{lease}).then(button)
  const click=(lease,node) => call('click_element',{lease,node})
  const caps=lease => call('capabilities',{lease})
  await assert.rejects(answer(acquire('control',10000),'Escape'),e => e.code==='denied')
  assert.deepEqual(await receipts(),[0,0]); assert.equal(ctx.gxdeDesktopSafety.snapshot().state,'idle')
  const first=(await answer(acquire('control',20000),'alt+y')).lease
  const capability=await caps(first)
  const resumed = { ...exec, agent: { id: exec.agent.id } }
  const release = ctx.tools.executable('gxde_desktop_release')
  await assert.rejects(release.execute({lease:first},resumed), /different agent/)
  await ctx.parallel('agent/disposed', {agent:resumed.agent})
  assert.equal((await caps(first)).level, 'control')
  assert.equal(capability.channel,'atspi'); assert.equal(capability.level,'control')
  assert.deepEqual(capability.observations,['inspect']); assert.deepEqual(capability.inputs,['clickElement','setText'])
  await assert.rejects(caps(first+'x'),e => e.code==='denied')
  const clicked=await answer(click(first,await inspect(first)),'alt+y')
  assert.deepEqual(clicked,{dispatched:true,verified:false})
  assert.deepEqual(await until(receipts, a => a[0]===1, 'local target click receipt'),[1,0])
  await call('release',{lease:first}); await assert.rejects(caps(first));
  t.diagnostic('local No: 0/0; local single-window grant and confirmed real AT-SPI click: target=1 sibling=0')

  const short=(await answer(acquire('control',1800),'alt+y')).lease; assert.notEqual(short,first)
  const oldNode=await inspect(short), expiring=settled(click(short,oldNode))
  await dialog() // Let this real confirm dialog remain open across the native monotonic deadline.
  await assert.rejects(click(short,oldNode),/pending/)
  const denied=await expiring; assert.equal(denied.error?.code,'denied')
  assert.equal(ctx.gxdeDesktopSafety.snapshot().state,'idle'); await assert.rejects(caps(short))
  await assert.rejects(click(short,oldNode)); assert.deepEqual(await receipts(),[1,0])
  t.diagnostic('TTL expired with input confirmation open: denied; stale/overlapping calls did not change either window')

  // Normal unload is not a durable stop. A replacement must ask for its own lease.
  await mount.dispose(); mount=await ctx.plugin(provider,{helperPath:helper})
  id=await target(() => call('list'))
  await assert.rejects(answer(acquire('observe',20000),'Escape'),e=>e.code==='denied')
  const observe=(await answer(acquire('observe',20000),'alt+y')).lease
  assert.notEqual(observe,short); assert.deepEqual((await caps(observe)).inputs,[])
  await assert.rejects(caps(short),e=>e.code==='denied')
  await assert.rejects(click(observe,await inspect(observe)),e=>e.code==='denied')
  await ctx.parallel('agent/disposed', {agent:exec.agent})
  assert.equal(ctx.gxdeDesktopSafety.snapshot().state, 'idle')
  await assert.rejects(caps(observe), /different agent/)
  exec.agent = resumed.agent

  const current=(await answer(acquire('control',20000),'alt+y')).lease
  const node=await inspect(current), inflight=settled(click(current,node)); await dialog()
  const safety=ctx.gxdeDesktopSafety, oldDefinition=ctx.tools.get('gxde_desktop_click_element')
  const stopping=safety.requestStop(); assert.equal(safety.snapshot().state,'stopped')
  await assert.rejects(click(current,node)); await stopping
  assert.ok((await inflight).error); await assert.rejects(acquire('control',20000),/terminal/)
  assert.deepEqual(await receipts(),[1,0]); await mount.dispose()
  mount=await ctx.plugin(provider,{helperPath:helper})
  await assert.rejects(call('list'))
  assert.equal(ctx.gxdeDesktopSafety.snapshot().state,'stopped')
  await assert.rejects(oldDefinition.execute({lease:current,node},exec),/terminal/)
  await assert.rejects(acquire('observe',20000),/terminal/)
  assert.deepEqual(await receipts(),[1,0])
  t.diagnostic('pending input and fresh helper after explicit stop: refused; target/sibling still 1/0')
})

test('supervised helper: complete commands buffered behind consent are discarded on stop', {timeout:14000}, async t => {
  const receipts=await windows(t)
  const child=spawn(helper,['--supervised'],{stdio:['pipe','pipe','inherit','pipe']})
  const closed=once(child,'close'), frames=[], pending=new Map()
  createInterface({input:child.stdout}).on('line',line => {
    const f=JSON.parse(line); frames.push(f)
    const finish=pending.get(f.id)
    if (finish) { pending.delete(f.id); finish(f) }
  })
  t.after(async()=>{ if (!child.stdio[3].writableEnded) child.stdio[3].end(); await closed })
  let seq=0
  const pack=(id,method,params) => JSON.stringify({id,method,params})+'\n'
  const request=async(method,params={}) => {
    const id=++seq, frame=new Promise(resolve=>pending.set(id,resolve)); child.stdin.write(pack(id,method,params))
    const f=await frame; if (f.error) throw Object.assign(Error(f.error.message),{code:f.error.code}); return f.result
  }
  const id=await target(()=>request('list'))
  const {lease}=await answer(request('acquire',{windowId:id,level:'control',ttlMs:20000}),'alt+y')
  const node=button(await request('inspect',{lease})), first=++seq, second=++seq, third=++seq
  const batch=pack(first,'clickElement',{lease,node})+pack(second,'inspect',{lease})+pack(third,'clickElement',{lease,node})
  assert.ok(Buffer.byteLength(batch)<4096); child.stdin.write(batch)
  await dialog(); assert.deepEqual(await receipts(),[0,0])
  child.stdio[3].end(); assert.deepEqual(await closed,[0,null])
  assert.ok(frames.some(f=>f.event==='safety' && f.value.state==='stopped'))
  assert.equal(frames.find(f=>f.id===first)?.error?.code,'stopped')
  assert.ok(!frames.some(f=>f.id===second || f.id===third)); assert.deepEqual(await receipts(),[0,0])
  t.diagnostic('real FIFO: 3 complete requests behind one observation; 1 interrupted, 2 not dispatched, target/sibling 0/0; helper exit 0')
})
