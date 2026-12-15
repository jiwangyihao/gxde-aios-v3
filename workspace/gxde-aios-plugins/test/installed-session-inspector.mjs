// Exercise the installed Session log tab itself, not a console log or a replacement viewer.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {statfs, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {networkInterfaces} from 'node:os';
import {contextHome} from './context-host.mjs';

const installed = createRequire('/mnt/host/package.json');
const viewer = '@deepseek-ai/dsh-experimental-session-inspector';
const route = {provider:'stock-check', model:'local-text'};
const prompt = 'Order 718: 12 cartons received, 2 damaged. How many are available?';
const answer = 'Order 718 has 10 cartons available.';
const key = randomUUID(), requestTag = randomUUID(), responseTag = randomUUID(), otherSetting = randomUUID();
const markers = [key, requestTag, responseTag, otherSetting];
const markerCount = text => markers.filter(value => text.includes(value)).length;
const report = {stage:'isolation', external:0, prompts:0, calls:0, tools:0, closures:0, views:[]};
const release = Promise.withResolvers(), arrived = Promise.withResolvers();
let host, browser, page, failure;
const receiver = createServer(async (req, res) => {
  try {
    assert.equal(++report.calls,1);
    assert.equal(req.method,'POST');
    assert.equal(req.url,'/v1/chat/completions');
    assert.ok(req.headers.authorization === 'Bearer ' + key && req.headers['x-local-check'] === requestTag);
    let raw = '';
    for await (const chunk of req) raw += chunk;
    assert.equal(markerCount(raw),0);
    const body = JSON.parse(raw);
    assert.equal(body.model,route.model);
    assert.equal(body.stream,true);
    assert.equal(body.messages.filter(m => m.role === 'user' && JSON.stringify(m.content).includes(prompt)).length,1);
    res.writeHead(200, {'content-type':'text/event-stream','x-reply-check':responseTag});
    res.flushHeaders();
    arrived.resolve();
    await release.promise;
    assert.ok(!res.destroyed);
    const id = randomUUID();
    for (const [delta, finish_reason] of [[{role:'assistant',content:answer},null],[{},'stop']]) {
      res.write('data: ' + JSON.stringify({id,model:route.model,object:'chat.completion.chunk',created:1,
        choices:[{index:0,delta,finish_reason}]}) + '\n\n');
    }
    res.end('data: [DONE]\n\n');
  } catch (error) {
    failure = error;
    arrived.resolve();
    if (!res.headersSent) res.writeHead(400);
    res.end();
  }
});

async function boot() {
  assert.equal(process.getuid(),1000);
  assert.equal(process.execPath,'/mnt/host/node_modules/node/bin/node');
  assert.equal(process.cwd(),'/tmp/home');
  assert.equal((await statfs('/tmp')).type,0x01021994);
  assert.deepEqual(Object.keys(networkInterfaces()),['lo']);
  assert.equal(process.env.RELAY,'false');
  const {workspace} = await contextHome();
  receiver.listen(0,'127.0.0.1');
  await once(receiver,'listening');
  const {startHost} = await import('/mnt/host/scripts/start-host.mjs');
  const base = [
    ...['ds-harness-remote','gxde-plugin-remote-companion','session-title-llm','session-title-first-prompt-llm',
      'session-title-all-prompts'].map(id => ({id,disabled:true})),
    {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
    {id:'session-controller',config:{nativeOpen:false}},
  ];
  report.stage = 'installed-inventory';
  await writeFile('/tmp/base.json',JSON.stringify(base),{flag:'wx'});
  host = await startHost({args:['--port','0'],patchFiles:['/tmp/base.json']});
  const entries = () => [...host.ctx.loader.entries()].map(entry => entry.options);
  const enabled = () => entries().filter(e => e.name === viewer && !e.disabled).length;
  const bundles = await host.ctx.pluginManager.listBundles();
  const a2a = /\ba2a\b|agent[-_ ]?to[-_ ]?agent/i;
  report.inventory = {bundles:bundles.length, entries:entries().length,
    a2aBundleNames:bundles.filter(b => a2a.test(b.name)).map(b => b.name),
    a2aEntries:entries().filter(e => a2a.test(e.name) || a2a.test(e.id)).length, defaultInspector:enabled()};
  assert.equal(report.inventory.defaultInspector,0);
  await host.shutdown.shutdown(0);
  host = undefined;
  report.stage = 'enable-session-log';
  process.env.INSPECTOR_TEXT_KEY = key;
  const peer = {api:'openai-completions',baseURL:`http://127.0.0.1:${receiver.address().port}/v1`,
    apiKeyEnv:'INSPECTOR_TEXT_KEY', models:[{id:route.model,input:['text'],contextWindow:32768,maxTokens:128}],
    retryPolicy:{mode:'normal',maxRetries:0}};
  await writeFile('/tmp/local.json',JSON.stringify([...base,
    {insert:[{id:'session-inspector',name:viewer}]},
    {id:'agent-default-model',config:route},
    {id:'llm-pi-ai',config:{providers:{[route.provider]:{...peer,headers:{'x-local-check':requestTag}},
      'unused-text':{...peer,displayName:otherSetting}}}},
    {id:'preset-standard',config:{id:'standard',name:'Local text',plugins:[
      {id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Answer briefly.',complete:true,includeRuntimeContext:false}},
    ]}},
  ]),{flag:'wx'});
  host = await startHost({args:['--port','0'],patchFiles:['/tmp/local.json']});
  const {ctx} = host;
  assert.equal(enabled(),1);
  assert.ok(!entries().some(e => e.name === '@deepseek-ai/dsh-experimental-inspector' && !e.disabled));
  assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'));
  ctx.on('tools/execute', () => { report.tools++; throw new Error('Text only'); }, {global:true,prepend:true});
  const login = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.equal(login.hostname,'127.0.0.1');
  browser = await installed('playwright').chromium.launch({executablePath:'/mnt/browser/chrome',
    args:['--disable-audio-input','--disable-audio-output','--disable-background-networking','--no-proxy-server']});
  const context = await browser.newContext({locale:'en-US',viewport:{width:1840,height:1240},serviceWorkers:'block'});
  const auth = await context.request.get(login.href,{maxRedirects:0});
  assert.ok([302,303].includes(auth.status()));
  await auth.dispose();
  async function rpc(method,request) {
    const rpcId = randomUUID();
    const response = await context.request.post(login.origin + '/api/' + method, {timeout:7500,
      data:{type:'client-request',method,rpcId,payload:{args:request ? {request} : {}}}});
    assert.equal(response.status(),200);
    const frame = await response.json();
    await response.dispose();
    assert.equal(frame.rpcId,rpcId);
    assert.ok(frame.result.ok,method);
    return frame.result.value;
  }
  const configured = (await rpc('settings/describe')).namespaces.find(n => n.ns === 'llm-pi-ai');
  assert.ok(JSON.stringify(configured.value).includes(otherSetting));
  const {workspaceId} = (await rpc('workspace/create',{path:workspace})).workspace;
  const {sessionId} = await rpc('session/create',{workspaceId,agentPreset:'standard'});
  await rpc('session/rename',{sessionId,title:'Order 718'});
  await rpc('session/selectModel',{sessionId,...route});
  await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === login.origin) return route.continue();
    report.external++;
    return route.abort();
  });
  page = await context.newPage();
  page.setDefaultTimeout(6500);
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/session/prompt') report.prompts++;
  });
  for (const [name,action] of [['Preview Notice','Continue'],['Add an API key to get started','Configure later']]) {
    const dialog = page.getByRole('dialog',{name,exact:true});
    await page.addLocatorHandler(dialog,() => dialog.getByRole('button',{name:action,exact:true}).click(),{times:1});
  }
  report.stage = 'select-session';
  await page.goto(login.origin+'/',{waitUntil:'domcontentloaded'});
  const row = page.locator(`[data-row-key="session:${sessionId}"]`);
  await row.waitFor();
  if (await row.getAttribute('aria-selected') !== 'true') await row.click();
  await page.locator(`[data-row-key="session:${sessionId}"][aria-selected="true"]`).waitFor();
  return {rpc,sessionId,row};
}

async function capture(label) {
  // Check all DOM text, including ellipsized cells, before retaining a full viewport.
  const rendered = await page.locator('body').evaluate(body => [body.textContent,
    ...Array.from(body.querySelectorAll('input,textarea'),el => el.value),
    ...Array.from(body.querySelectorAll('[title],[aria-label]'),el => [el.title,el.getAttribute('aria-label')])]);
  assert.equal(markerCount(JSON.stringify(rendered)),0);
  await page.screenshot({path:`/mnt/out/${label}.png`});
}

async function exercise() {
  const {rpc,sessionId,row} = await boot();
  const box = page.getByRole('region',{name:'Raw log',exact:true});
  const tab = page.locator('[data-dockkit-tab]').filter({hasText:'Session log'});
  const button = name => page.getByRole('button',{name,exact:true});
  const history = async () => {
    const result = await rpc('session/events',{address:{kind:'session',sessionId},maxMessages:128});
    assert.equal(result.hasMore,false);
    const events = result.records.map(r => r.event);
    assert.ok(events.length && events.every((e,i) => e.seq === i && !e.type.startsWith('tool/')));
    assert.equal(markerCount(JSON.stringify(events)),0);
    return events;
  };
  async function openLog() {
    const open = button('Open right sidebar');
    if (await open.isVisible()) await open.click();
    const entry = page.locator('[data-sidebar-right-guide-entry="session-inspector-log"]');
    if (!await entry.isVisible() && await button('New tab').isVisible()) await button('New tab').click();
    await entry.click();
    await box.waitFor();
    assert.equal(await tab.count(),1);
  }
  async function closeLog(label) {
    report.stage = 'close-' + label;
    await tab.hover();
    await tab.locator('[data-dockkit-tab-close]').click();
    await tab.waitFor({state:'detached'});
    await box.waitFor({state:'detached'});
    assert.equal(await row.getAttribute('aria-selected'),'true');
    report.closures++;
    await capture(label + '-closed');
  }
  async function inspect(label, events, event, expected) {
    report.stage = label + '-summary';
    const rows = box.locator('tbody tr[aria-selected]');
    const selected = rows.filter({has:page.locator('td:first-child').getByText(String(event.seq),{exact:true})})
      .filter({has:page.getByRole('button',{name:event.type,exact:true})});
    await selected.waitFor();
    const {expandAssistantStream} = await import(installed.resolve('@deepseek-ai/dsh-llm'));
    const expectedRows = [];
    for (const item of events) {
      expectedRows.push([item.seq,item.type]);
      if (item.type !== 'assistant/message') continue;
      // Stream children have their own numeric indexes, not session sequence numbers.
      for (const [index,{chunk}] of expandAssistantStream(item.data.stream).entries()) {
        expectedRows.push([index,chunk.type]);
      }
    }
    if (event.type === 'assistant/message') {
      const block = rows.filter({has:page.getByRole('button',{name:'block-start',exact:true})});
      await block.waitFor();
      const toggle = block.locator('button[aria-expanded]');
      if (await toggle.getAttribute('aria-expanded') === 'false') await toggle.click();
      await box.getByRole('button',{name:'text-delta',exact:true}).first().waitFor();
    }
    const visible = await rows.evaluateAll(nodes => nodes.map(node => {
      const cells = node.querySelectorAll('td');
      return {seq:cells[0].innerText.trim(),type:cells[1].querySelector('button:last-of-type').innerText,
        summary:cells[cells.length-1].textContent};
    }));
    const indexed = visible.filter(r => /^\d+$/.test(r.seq));
    assert.deepEqual(indexed.map(r => [Number(r.seq),r.type]),expectedRows);
    if (event.type === 'assistant/message') {
      assert.ok(indexed.some(r => r.type === 'text-delta' && r.summary.includes(expected)));
    }
    const markerHits = markerCount(JSON.stringify(visible));
    assert.equal(markerHits,0);
    assert.ok(indexed.some(r => r.summary.trim()));
    assert.equal(await row.getAttribute('aria-selected'),'true');
    await capture(label);
    report.stage = label + '-detail';
    await selected.locator('td:last-child button').click();
    await box.getByText('Raw data',{exact:true}).waitFor();
    // The installed JSON tree renders a quoted value next to each field name.
    const value = box.locator('details li > span').filter({hasText:/^text: ?$/})
      .locator('..').getByText(JSON.stringify(expected),{exact:true}).first();
    await value.waitFor();
    await value.scrollIntoViewIfNeeded();
    assert.equal(await selected.getAttribute('aria-selected'),'true');
    await capture(label+'-detail');
    await box.getByRole('button',{name:'Close',exact:true}).click();
    await box.getByText('Raw data',{exact:true}).waitFor({state:'detached'});
    assert.deepEqual(await history(),events);
    report.views.push({label,events:events.length,streamRows:expectedRows.length-events.length,summaries:visible.length,
      detail:{seq:event.seq,type:event.type},markerHits});
    return indexed;
  }
  report.stage = 'open-initial';
  await openLog();
  const initial = await history();
  assert.ok(!initial.some(e => e.type === 'turn/start'));
  await capture('initial');
  report.stage = 'send';
  const editor = page.locator('[data-composer-input][contenteditable="true"]');
  await editor.fill(prompt);
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/session/prompt'),button('Send message').click(),
  ]);
  const request = response.request().postDataJSON().payload.args.request;
  assert.ok((await response.json()).result.value.accepted);
  assert.equal(request.sessionId,sessionId);
  let timer;
  try {
    await Promise.race([arrived.promise,new Promise((_,reject) => {timer = setTimeout(() => reject(new Error('No inference')),6000);})]);
  } finally { clearTimeout(timer); }
  if (failure) throw failure;
  const pending = await history();
  const user = pending.find(e => e.type === 'user/message' && e.data.source.rpcId === request.requestId);
  assert.ok(user && !pending.some(e => e.type === 'turn/end'));
  await inspect('pending',pending,user,prompt);
  await closeLog('pending');
  assert.deepEqual(await history(),pending);
  report.stage = 'closed-completion';
  release.resolve();
  await page.getByText(answer,{exact:true}).first().waitFor();
  assert.equal((await rpc('session/wait',{sessionId,timeoutMs:5000})).reason,'idle');
  assert.equal(await box.count(),0);
  const complete = await history();
  const replies = complete.filter(e => e.type === 'assistant/message');
  assert.equal(replies.length,1);
  assert.equal(complete.find(e => e.type === 'turn/end').data.reason.kind,'completed');
  report.stage = 'reopen';
  await openLog();
  const first = await inspect('complete',complete,replies[0],answer);
  await closeLog('complete');
  report.stage = 'reopen-again';
  await openLog();
  assert.deepEqual(await inspect('reopened',complete,replies[0],answer),first);
  assert.deepEqual([report.prompts,report.calls,report.tools,report.external],[1,1,0,0]);
}

try {
  try { await exercise(); } finally {
    release.resolve();
    await browser?.close();
    await host?.shutdown.shutdown(0);
    receiver.closeAllConnections();
    if (receiver.listening) await new Promise(resolve => receiver.close(resolve));
  }
  report.stage = 'complete';
} catch (error) {
  const cause = failure ?? error;
  report.failure = {kind:cause.name,line:cause.stack?.match(/installed-session-inspector\.mjs:(\d+)/)?.[1]};
  process.exitCode = 1;
}
const output = JSON.stringify(report,null,2);
assert.equal(markerCount(output),0);
await writeFile('/mnt/out/result.json',output+'\n',{flag:'wx',mode:0o600});
