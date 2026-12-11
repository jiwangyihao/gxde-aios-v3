// Open citations from the installed DSH client in a disposable loopback namespace.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, readlink, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {networkInterfaces} from 'node:os';

const papers = [
  {path: '/archive/alpha?edition=first%20copy', fragment: 'reading-a', title: 'Alpha field notes', excerpt: 'Alpha recorded twelve samples.'},
  {path: '/archive/beta?edition=second%20copy', fragment: 'reading-b', title: 'Beta field notes', excerpt: 'Beta recorded seven samples.'},
];
const orders = {exa: [1, 0], perplexity: [0, 1]};
const answer = 'Alpha recorded twelve samples [1]. Beta recorded seven [2].';
const resultFile = '/out/cited-sources.json';
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const html = p => `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${p.title}</title><link rel="icon" href="data:,"></head><body><main><h1>${p.title}</h1><p id="${p.fragment}">${p.excerpt}</p></main></body></html>`;

function check(report) {
  assert.equal(report.complete, true);
  assert.deepEqual(report.searchRequests, ['exa', 'perplexity']);
  assert.equal(report.unexpectedRequests, 0);
  assert.deepEqual(report.rows.map(row => row.provider), Object.keys(orders));
  assert.equal(new Set(report.rows.map(row => row.sessionId)).size, 2);
  assert.equal(report.visits.length, 4);
  let request = 0;
  for (const row of report.rows) {
    assert.equal(row.answer, row.provider === 'perplexity' ? answer : '');
    assert.match(row.sessionId, /^session-[\w-]+$/);
    assert.equal(row.beforeClicks, request);
    assert.equal(row.links.length, 2);
    for (const [index, paperIndex] of orders[row.provider].entries()) {
      const paper = papers[paperIndex], link = row.links[index], visit = report.visits[request++];
      const url = new URL(link.href);
      assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.2');
      assert.ok(Number(url.port) > 0 && !url.username && !url.password);
      assert.equal(url.pathname + url.search, paper.path); assert.equal(url.hash, '#' + paper.fragment);
      assert.equal(link.ordinal, index + 1); assert.equal(link.title, paper.title); assert.equal(link.snippet, paper.excerpt);
      assert.equal(link.finalURL, link.href); assert.equal(link.documentTitle, paper.title); assert.equal(link.documentText, paper.excerpt);
      assert.equal(link.httpStatus, 200); assert.equal(link.responseSha256, hash(html(paper)));
      assert.deepEqual(visit, {provider: row.provider, ordinal: index + 1, method: 'GET', path: paper.path, bodySha256: link.responseSha256});
    }
  }
}

async function run() {
  assert.equal(process.version, 'v24.12.0'); assert.equal(process.getuid(), 1000);
  assert.equal(process.cwd(), process.env.HOME); assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  for (const kind of ['net', 'pid', 'mnt']) {
    const outer = process.env['SEARCH_OUTER_' + kind.toUpperCase()];
    assert.match(outer ?? '', new RegExp('^' + kind + ':\\[[0-9]+\\]$'));
    assert.notEqual(await readlink('/proc/self/ns/' + kind), outer);
  }
  for (const kind of ['pid','net','mnt']) assert.equal(await readlink('/proc/self/ns/'+kind), await readlink('/proc/1/ns/'+kind));
  assert.equal(process.cwd(), '/work/cited-sources-home');
  const mounts = new Map((await readFile('/proc/self/mountinfo','utf8')).trimEnd().split('\n').map(line => {
    const [left, right] = line.split(' - '), fields = left.split(' ');
    return [fields[4], {options:fields[5].split(','), type:right.split(' ')[0]}];
  }));
  for (const path of ['/work','/tmp','/run']) assert.equal(mounts.get(path)?.type, 'tmpfs');
  for (const path of ['/opt/host','/suite','/archives','/browser','/usr']) assert.ok(mounts.get(path)?.options.includes('ro'));
  assert.equal((await readFile('/proc/net/route','utf8')).trim().split('\n').length, 1);
  const status = await readFile('/proc/self/status', 'utf8');
  assert.match(status, /^NoNewPrivs:\s+1$/m); assert.match(status, /^CapEff:\s+0+$/m);
  for (const key of ['DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS','EXA_API_KEY','PERPLEXITY_API_KEY','DSH_WEB_SEARCH_PROVIDER','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY']) assert.equal(process.env[key], undefined);
  const stock = createRequire('/opt/host/package.json');
  const {LlmAdapter} = await import(stock.resolve('@deepseek-ai/dsh-llm'));
  const {chromium} = stock('playwright');
  const report = {rows: [], searchRequests: [], visits: [], unexpectedRequests: 0, complete: false};
  const servers = [], secrets = {exa: randomUUID(), perplexity: randomUUID()};
  const keyNames = {exa: 'EXA_API_KEY', perplexity: 'PERPLEXITY_API_KEY'};
  let host, browser, page, armed, turn, failure;
  async function listen(address, handle) {
    const server = createServer((req, res) => {
      void (async () => handle(req, res))().catch(() => {
        report.unexpectedRequests++;
        if (!res.headersSent) res.writeHead(400);
        res.end();
      });
    });
    servers.push(server); server.listen(0, address); await once(server, 'listening');
    return `http://${address}:${server.address().port}`;
  }
  try {
    const source = await listen('127.0.0.2', (req, res) => {
      assert.ok(armed && req.method === 'GET' && req.url === armed.paper.path);
      assert.equal(req.headers.cookie, undefined); assert.equal(req.headers.authorization, undefined);
      assert.equal(req.headers['sec-fetch-dest'], 'document');
      const body = html(armed.paper);
      report.visits.push({provider: armed.provider, ordinal: armed.ordinal, method: req.method, path: req.url, bodySha256: hash(body)});
      armed = undefined;
      res.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store'}); res.end(body);
    });
    const urls = papers.map(p => source + p.path + '#' + p.fragment);
    const origins = {};
    for (const provider of Object.keys(orders)) {
      origins[provider] = await listen('127.0.0.1', async (req, res) => {
        assert.equal(turn?.provider, provider); assert.equal(req.method, 'POST');
        assert.equal(req.headers.authorization, 'Bearer ' + secrets[provider]);
        assert.equal(req.url, provider === 'exa' ? '/search' : '/chat/completions');
        const chunks = []; for await (const chunk of req) chunks.push(chunk);
        const body = JSON.parse(Buffer.concat(chunks));
        assert.equal(provider === 'exa' ? body.query : body.messages.at(-1).content, turn.query);
        report.searchRequests.push(provider);
        const records = [1, 0].map(i => ({url: urls[i], title: papers[i].title, snippet: papers[i].excerpt}));
        const response = provider === 'exa'
          ? {results: records.map(r => ({url: r.url, title: r.title, highlights: [r.snippet]}))}
          : {choices: [{message: {content: answer}}], citations: urls, search_results: records};
        res.writeHead(200, {'content-type': 'application/json'}); res.end(JSON.stringify(response));
      });
    }
    class SearchTurn extends LlmAdapter {
      async resolveModel(provider, id) { return {provider, id, name: 'Local search request', context: {contextWindow: 65536}}; }
      async listModels(provider) { return [await this.resolveModel(provider, 'source-check')]; }
      async *stream(options) {
        assert.ok(turn && options.sessionId === turn.sessionId && !options.purpose);
        if (++turn.streams === 1) {
          const block = {type: 'tool-call', id: turn.callId, name: 'web_search', arguments: JSON.stringify({queries: [turn.query]})};
          yield {type:'block-start', index:0, blockType:'tool-call'};
          yield {type:'tool-call-delta', index:0, id:block.id, name:block.name, argumentsDelta:block.arguments};
          yield {type:'block-end', index:0, block}; yield {type:'finish', reason:{kind:'tool-calls'}};
        } else {
          assert.equal(turn.streams, 2);
          assert.ok(options.messages.some(m => m.role === 'tool' && m.toolCallId === turn.callId && !m.isError));
          const text = 'Search complete.';
          yield {type:'block-start', index:0, blockType:'text'}; yield {type:'text-delta', index:0, text};
          yield {type:'block-end', index:0, block:{type:'text',text}}; yield {type:'finish', reason:{kind:'stop'}};
        }
      }
    }
    const overlay = process.env.TMPDIR + '/cited-sources.patch.json';
    await writeFile(overlay, JSON.stringify([
      ...['session-title-llm','workspace-changes','llm-pi-ai','llm-deepseek','llm-deepseek-account','web-search-deepseek','web-deepseek-api','session-telemetry-otel','desktop-product-telemetry','product-analytics','open-in-app'].map(id => ({id,disabled:true})),
      {id:'ds-harness-remote',config:{enabled:false}}, {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
      {id:'session-controller',config:{nativeOpen:false}}, {id:'agent-default-model',config:{provider:'owned-search',model:'source-check'}},
      ...Object.keys(orders).map(id => ({id:'web-search-'+id,config:{baseURL:origins[id]}})),
    ]), {flag:'wx',mode:0o600});
    for (const id of Object.keys(orders)) process.env[keyNames[id]] = secrets[id];
    try {
      const {startHost} = await import('/opt/host/scripts/start-host.mjs');
      host = await startHost({patchFiles:['/work/addon/both.patch.json',overlay],args:['--port','0']});
    } finally { for (const name of Object.values(keyNames)) delete process.env[name]; }
    host.ctx.llm.registerAdapter(['owned-search'], new SearchTurn());
    // The server role owns the private network, filesystem and PID namespace. Chromium uses its disposable profile there.
    browser = await chromium.launch({executablePath:'/browser/chrome', headless:true, chromiumSandbox:false, args:['--no-proxy-server','--disable-background-networking','--disable-dev-shm-usage']});
    report.browserVersion = browser.version();
    report.nodeVersion = process.version;
    const context = await browser.newContext({locale:'en-US', serviceWorkers:'block', viewport:{width:1280,height:960}});
    context.setDefaultTimeout(12000);
    const login = new URL(host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl()));
    assert.equal(login.hostname,'127.0.0.1');
    await context.grantPermissions(['local-network-access'], {origin:login.origin});
    await context.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin === login.origin || (armed && req.isNavigationRequest() && req.method() === 'GET' &&
          url.origin === source && url.pathname+url.search === armed.paper.path)) return route.continue();
      report.unexpectedRequests++;
      return route.abort('blockedbyclient');
    });
    const response = await context.request.get(login.href,{maxRedirects:0}); assert.ok([302,303].includes(response.status())); await response.dispose();
    async function rpc(method, args) {
      const rpcId = randomUUID();
      const response = await context.request.post(login.origin+'/api/'+method, {data:{type:'client-request',rpcId,method,payload:{args}}});
      try { assert.equal(response.status(),200); const frame = await response.json(); assert.equal(frame.rpcId,rpcId); assert.equal(frame.result.ok,true); return frame.result.value; }
      finally { await response.dispose(); }
    }
    const {workspace} = await host.ctx.workspaceController.create({path:process.env.HOME+'/workspace'});
    for (const provider of Object.keys(orders)) {
      const web = (await rpc('settings/describe',{})).namespaces.find(n => n.ns === 'web');
      await rpc('settings/update',{ns:'web',expectedRevision:web.revision,patch:{searchProvider:provider}});
      assert.equal(host.ctx.web.selectSearchProvider().id,provider);
      const {sessionId} = await host.ctx.sessionController.create({workspaceId:workspace.workspaceId,agentPreset:'standard'});
      const title = provider+' source documents'; await host.ctx.sessionController.rename({sessionId,title});
      await host.ctx.sessionController.selectModel({sessionId,provider:'owned-search',model:'source-check'});
      turn = {sessionId,provider,query:title,callId:randomUUID(),streams:0};
      const ack = await rpc('session/prompt',{request:{sessionId,requestId:randomUUID(),mode:'queue',content:[{type:'text',text:title}]}});
      assert.ok(ack.accepted); assert.equal((await rpc('session/wait',{request:{sessionId,timeoutMs:8000}})).reason,'idle'); assert.equal(turn.streams,2);
      report.rows.push({provider,sessionId,title,links:[]}); turn = undefined;
    }
    assert.equal(report.visits.length,0); assert.deepEqual(report.searchRequests,['exa','perplexity']);
    page = await context.newPage(); await page.goto(login.origin,{waitUntil:'domcontentloaded'});
    const notice = page.getByRole('heading',{name:'Preview Notice',exact:true});
    await page.addLocatorHandler(notice, () => page.getByRole('button',{name:'Continue',exact:true}).click());
    const tree = page.getByRole('tree',{name:'Sessions',exact:true}); await tree.waitFor();
    const workspaceItem = tree.locator('[role="treeitem"][data-row-key^="workspace:"]');
    const reconnect = page.getByRole('button',{name:/disconnected, reconnect now/i});
    await workspaceItem.waitFor(); if (await workspaceItem.getAttribute('aria-expanded') !== 'true') await workspaceItem.click();
    for (const row of report.rows) {
      const session = tree.locator(`[role="treeitem"][data-row-key="session:${row.sessionId}"]`);
      await session.or(reconnect).first().waitFor();
      if (!await session.isVisible() && await reconnect.isVisible()) await reconnect.click();
      await session.click(); assert.ok((await session.innerText()).includes(row.title));
      const pane = page.locator(`[data-conversation-content][data-conversation-session="${row.sessionId}"]`); await pane.waitFor();
      const tool = pane.locator('[data-tool="web_search"]');
      if (!await tool.isVisible()) {
        const group = pane.getByRole('button',{name:'Searched the web',exact:true});
        if (!await group.isVisible()) await pane.getByRole('button',{name:/^Completed in /}).click();
        if (!await tool.isVisible()) await group.click();
      }
      const card = tool.locator('[data-web="search"]'); if (!await card.isVisible()) await tool.getByRole('button').first().click();
      await card.waitFor(); const list = card.locator('ol > li'); assert.equal(await list.count(),2);
      const paragraphs = card.locator('p');
      assert.equal(await paragraphs.count(), row.provider === 'perplexity' ? 1 : 0);
      if (row.provider === 'perplexity') await paragraphs.waitFor({state:'visible'});
      row.answer = (await paragraphs.allInnerTexts()).join('\n');
      row.beforeClicks = report.visits.length;
      for (const [index, paperIndex] of orders[row.provider].entries()) {
        const paper = papers[paperIndex], item = list.nth(index), link = item.getByRole('link');
        const href = await link.getAttribute('href'); assert.equal(href,urls[paperIndex]);
        const metadata = item.locator(':scope > div').first();
        await metadata.waitFor({state:'visible'});
        const title = await link.innerText(), snippet = await metadata.innerText();
        assert.equal(title,paper.title); assert.equal(snippet,paper.excerpt);
        armed = {provider:row.provider,ordinal:index+1,paper};
        const [tab, res] = await Promise.all([context.waitForEvent('page'), context.waitForEvent('response', r => r.url() === source+paper.path && r.request().isNavigationRequest()), link.click()]);
        try {
          await tab.waitForURL(href); const documentTitle = await tab.title();
          assert.equal(await tab.getByRole('heading',{level:1}).innerText(),paper.title);
          const fragment = tab.locator('#'+paper.fragment);
          await fragment.waitFor({state:'visible'});
          const documentText = await fragment.innerText();
          row.links.push({ordinal:index+1,title,snippet,href,finalURL:tab.url(),documentTitle,documentText,httpStatus:res.status(),responseSha256:hash(await res.body())});
          assert.equal(armed,undefined);
        } finally { await tab.close(); }
      }
    }
  } catch (error) {
    failure = error;
    if (page && !page.isClosed()) {
      const sidebar = page.getByRole('tree',{name:'Sessions',exact:true});
      const state = {searchRequests:report.searchRequests, visits:report.visits.length, unexpectedRequests:report.unexpectedRequests,
        sessionRows:await sidebar.locator('[data-row-key^="session:"]').count(),
        workspaceExpanded:await sidebar.locator('[data-row-key^="workspace:"][aria-expanded="true"]').count(),
        disconnected:await page.getByRole('button',{name:/disconnected, reconnect now/i}).isVisible(),
        expectedSessions:await Promise.all(report.rows.map(row => sidebar.locator(`[data-row-key="session:${row.sessionId}"]`).count())),
        previewNotice:await page.getByRole('heading',{name:'Preview Notice',exact:true}).isVisible()};
      await writeFile('/out/cited-sources.failure.json',JSON.stringify(state)+'\n',{flag:'wx',mode:0o600});
    }
  }
  finally {
    process.exitCode = 1;
    try { await browser?.close(); } catch (error) { failure ??= error; }
    try { await host?.shutdown.shutdown(1); } catch (error) { failure ??= error; }
    for (const server of servers) {
      if (!server.listening) continue;
      const stopped = once(server,'close'); server.close(); server.closeAllConnections(); await stopped;
    }
  }
  if (failure) throw failure;
  report.complete = true; check(report);
  await writeFile(resultFile, JSON.stringify(report,null,2)+'\n',{flag:'wx',mode:0o600});
  process.exitCode = 0;
}

try {
  if (process.argv.length === 3 && process.argv[2] === '--check') check(JSON.parse(await readFile(resultFile,'utf8')));
  else { assert.equal(process.argv.length,2); await run(); }
} catch (error) {
  const line = /cited-sources\.mjs:(\d+)/.exec(String(error.stack))?.[1] ?? 'startup';
  console.error('Cited source verification failed at line', line);
  process.exitCode = 1;
}
