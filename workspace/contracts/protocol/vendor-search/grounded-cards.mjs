// Observe a clean, installed Web client. Do not submit, edit or open cited URLs.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';

const phase = process.argv[2];
assert.ok(['hot', 'cold'].includes(phase));
const hash = text => createHash('sha256').update(text).digest('hex');
const report = { phase, cards: [], prompts: 0, otherOrigins: 0 };
let context, page, stage = 'start';

async function frameCard(card, turn) {
  // The sticky composer overlays part of the scrollport. Playwright can consider
  // a row fully intersecting while its answer and links are behind the editor.
  const visible = await card.evaluate(async node => {
    const scroll = node.closest('[data-conversation-scroll]');
    const composer = scroll.querySelector('[data-composer-seat]');
    const viewport = scroll.getBoundingClientRect();
    const top = Math.max(0, viewport.top);
    const bottom = () => Math.min(innerHeight, viewport.bottom, composer.getBoundingClientRect().top);
    const before = node.getBoundingClientRect();
    scroll.scrollBy({top:(before.top + before.bottom - top - bottom()) / 2, behavior:'instant'});
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const box = node.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0 || box.top < top || box.bottom > bottom() ||
        box.left < Math.max(0, viewport.left) || box.right > Math.min(innerWidth, viewport.right)) return false;
    return [...node.querySelectorAll('[data-web="search"], [data-error="true"], a[href]')].every(part => {
      const rect = part.getBoundingClientRect();
      return part.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2));
    });
  });
  assert.ok(visible, `Search card ${turn} is clipped or covered`);
  if (phase === 'hot') await page.screenshot({path:`/mnt/run/turn-${turn}.png`});
}

async function inspect({turn, callId, meta, error, toolTextSha256, querySha256, queryHashes, replySha256, provider}) {
  const external = provider === 'deepseek-search-api';
  const batch = queryHashes !== undefined;
  assert.ok(Number.isSafeInteger(turn));
  assert.match(callId, /^call_[a-f0-9]+$/);
  const state = error ? 'error' : 'ok';
  const card = page.locator('[data-chat-call-id="' + callId + '"] [data-tool="web_search"][data-state="' + state + '"]');
  stage = 'turn-' + turn;
  await card.waitFor({state:'attached'});
  const toggle = page.locator('button[data-turn-process="' + turn + '"][aria-expanded="false"]');
  if (await toggle.isVisible()) await toggle.click();
  const step = page.locator('[data-step-process]').filter({has:card});
  const button = step.locator('button[data-process-activity][aria-expanded="false"]');
  if (await button.isVisible()) await button.click();
  await card.waitFor();
  await card.scrollIntoViewIfNeeded();
  assert.equal(await card.evaluate(node => node.closest('[data-chat-turn]')?.dataset.chatTurn), String(turn));
  stage = 'detail-' + turn;
  const detail = card.locator(error ? '[data-error="true"]' : '[data-web="search"]');
  if (!await detail.isVisible()) await card.getByText('Search', {exact:true}).first().click();
  await detail.waitFor();
  await detail.scrollIntoViewIfNeeded();
  const observed = {turn, callId, state, sources:[]};
  report.cards.push(observed);
  if (error) {
    const text = await detail.innerText();
    assert.match(text, provider === 'dashscope' ? /DashScope did not return a verifiable search/
      : /Google Search returned no verifiable grounded answer/);
    assert.equal(hash(text),toolTextSha256);
    assert.equal(await card.locator('[data-web], a[href]').count(),0);
    observed.error = text;
  } else {
    const links = detail.locator('ol > li > a[href]');
    await links.first().waitFor();
    observed.sources = await links.evaluateAll(nodes => nodes.map(a => ({
      number:a.parentElement.value, title:a.innerText.trim(), url:a.href,
    })));
    assert.deepEqual(observed.sources, meta.sources.map(({title,url},i)=>({number:i+1,title,url})));
    if (external) {
      assert.equal(await detail.locator(':scope > div').count(),0);
      await detail.getByText(meta.sources[0].snippet,{exact:true}).waitFor();
    } else observed.answer = (await detail.locator(':scope > div').first().innerText()).trim();
    if (batch) {
      // The card renders Markdown headings and soft line breaks, not raw Markdown.
      const headings = await detail.getByRole('heading').allInnerTexts();
      assert.deepEqual(headings.map(hash), queryHashes);
      const compact = text => text.replace(/\s+/g, ' ').trim();
      assert.equal(compact(observed.answer), compact(meta.answer.replace(/^### /gm, '')));
    } else assert.equal(observed.answer,meta.answer);
  }
  await frameCard(card, turn);
  stage = 'assistant-' + turn;
  const label = external ? 'External result:' : provider === 'dashscope' && error ? 'No attributable search result.'
    : batch ? (error ? 'The combined search failed.' : 'Weather:')
    : error ? 'No verifiable source for this query.' : turn === 1 || provider === 'dashscope' ? 'Based on the sources:' : 'Second answer:';
  const reply = page.locator('[data-chat-node-key][data-chat-turn="' + turn + '"]').filter({hasText:label});
  await reply.waitFor();
  await reply.scrollIntoViewIfNeeded();
  const citations = await reply.locator('a[href]').evaluateAll(nodes => nodes.map(a=>({title:a.innerText.trim(),url:a.href})));
  const sources = (meta?.sources ?? []).map(({title,url})=>({title,url}));
  // The shared source appears in both clauses but only once in the merged card.
  assert.deepEqual(citations, batch && !error ? [sources[0], sources[2], sources[1], sources[0]] : sources);
  const text = (await reply.innerText()).trim();
  const prefix = external ? label : label + ' ' + (meta?.answer ?? '');
  const expected = error ? label : batch ? 'Weather: Alpha Beta. Sea: Gamma Alpha.'
    : prefix + ' ' + citations.map(s=>s.title).join(' ');
  assert.equal(text,expected);
  const links = citations.map(s=>'['+s.title+']('+s.url+')');
  const markdown = error ? label : batch ? 'Weather: '+links[0]+' '+links[1]+'. Sea: '+links[2]+' '+links[3]+'.'
    : prefix + ' ' + links.join(' ');
  assert.equal(hash(markdown),replySha256);
  observed.reply = {text,citations,sha256:hash(markdown)};
  // Inspect the full argument array when the summary is replaced by an error
  // or when a multi-query card repeats its queries as headings.
  let queryView = card;
  if (error || batch) {
    stage = 'inspect-input-' + turn;
    await card.getByRole('button', {name:'Inspect', exact:true}).click();
    await page.locator('[data-trajectory-row-key][data-kind="tool"][aria-selected="true"]').waitFor();
    await page.locator('#trajectory-detail-input').click();
    queryView = page.locator('#trajectory-detail-panel[aria-labelledby="trajectory-detail-input"]');
  }
  const queries = (await queryView.innerText()).match(/local-query-[a-f0-9-]+/gi) ?? [];
  assert.deepEqual(queries.map(hash), queryHashes ?? [querySha256]);
  if (batch) observed.queryHashes = queries.map(hash);
  else observed.querySha256 = hash(queries[0]);
  observed.queryView = error || batch ? 'trajectory-input' : 'search-card';
  if (provider && error) await page.getByRole('tab',{name:'Chat',exact:true}).click();
}

async function inspectCounts(records) {
  stage = 'trajectory-counts';
  await page.getByRole('tab',{name:'Trajectory',exact:true}).click();
  await page.getByRole('button',{name:'Collapse turns',exact:true}).click();
  const rows = page.locator('[data-collapsed-summary="turn"]');
  await rows.nth(records.length-1).waitFor();
  assert.equal(await rows.count(),records.length);
  report.turnSummaries = [];
  report.turnCounts = [];
  for (const [i,record] of records.entries()) {
    const row = rows.nth(i);
    await row.scrollIntoViewIfNeeded();
    const summary = await row.innerText();
    report.turnSummaries.push(summary);
    // These are DSH tool invocations, not server-side service usage or links.
    const count = /\b(\d+) tool calls?\b/.exec(summary);
    assert.ok(count);
    report.turnCounts.push(Number(count[1]));
    assert.equal(Number(count[1]),record.toolCalls);
  }
}

async function observe({login, sessionId, workspaceId, records}) {
  assert.equal(process.getuid(),1000);
  assert.deepEqual(Object.keys(networkInterfaces()),['lo']);
  const url = new URL(login);
  assert.ok(url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port);
  assert.match(sessionId,/^session-[a-z0-9-]+$/i);
  assert.match(workspaceId,/^[a-z0-9-]+$/i);
  const {chromium} = createRequire('/mnt/host/package.json')('playwright');
  context = await chromium.launchPersistentContext('/tmp/web-' + phase, {
    executablePath:'/mnt/browser/chrome', headless:true, locale:'en-US', serviceWorkers:'block',
    viewport:{width:1600,height:1100}, acceptDownloads:false,
    args:['--no-proxy-server','--disable-background-networking','--disable-component-update','--disable-sync','--no-first-run'],
  });
  report.browser = context.browser().version();
  context.setDefaultTimeout(6500);
  assert.equal((await context.cookies()).length,0);
  stage = 'owner';
  const response = await context.request.get(url.href,{maxRedirects:0});
  assert.ok([302,303].includes(response.status()));
  await response.dispose();
  await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === url.origin) return route.continue();
    report.otherOrigins++;
    return route.abort();
  });
  page = context.pages()[0] ?? await context.newPage();
  page.on('request', r => { if (new URL(r.url()).pathname === '/api/session/prompt') report.prompts++; });
  for (const [name,button] of [['Preview Notice','Continue'],['Add an API key to get started','Configure later']]) {
    const dialog = page.getByRole('dialog',{name,exact:true});
    await page.addLocatorHandler(dialog,()=>dialog.getByRole('button',{name:button,exact:true}).click(),{times:1});
  }
  stage = 'workspace';
  const [listed] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/session/list' && r.request().method() === 'POST'),
    page.goto(url.origin+'/',{waitUntil:'domcontentloaded'}),
  ]);
  const listing = await listed.json();
  assert.ok(listing.result.ok && listing.result.value.items.some(item => item.sessionId === sessionId));
  const session = page.locator('[data-row-key="session:' + sessionId + '"]');
  // On a fresh profile the client selects its provisional row and expands
  // the current workspace after session.list. Do not toggle it closed.
  stage = 'workspace-ready';
  await page.locator('[data-composer-input][contenteditable="true"]').waitFor();
  await page.locator('[data-row-key="workspace:' + workspaceId + '"][aria-expanded="true"]').waitFor();
  stage = 'session-row';
  await session.waitFor();
  stage = 'session-click';
  if (await session.getAttribute('aria-selected') !== 'true') await session.click();
  stage = 'session-selection';
  await page.locator('[data-row-key="session:' + sessionId + '"][aria-selected="true"]').waitFor();
  report.sessionId = sessionId;
  for (const record of records) await inspect(record);
  if (records[0].provider) await inspectCounts(records);
  assert.equal(report.prompts,0);
  assert.equal(report.otherOrigins,0);
}

process.once('message', async data => {
  try { await observe(data); }
  catch (e) {
    report.failure = {stage,name:e.name,line:/grounded-cards\.mjs:(\d+)/.exec(e.stack ?? '')?.[1]};
    if (page && !page.isClosed()) {
      report.failure.rows = await page.locator('[data-row-key], [data-chat-call-id], [data-chat-node-key], [role="dialog"]').evaluateAll(nodes =>
        nodes.map(n => [n.dataset.rowKey, n.getAttribute('aria-expanded'), n.getAttribute('aria-selected'),
          n.dataset.chatCallId, n.dataset.chatTurn, n.dataset.chatFlowKind, n.getAttribute('role'), n.getClientRects().length]));
      await page.screenshot({path:'/mnt/run/'+phase+'-failed.png'});
    }
    process.exitCode = 1;
  } finally {
    await context?.close();
    await writeFile('/mnt/run/'+phase+'-web.json',JSON.stringify(report,null,2)+'\n',{flag:'wx',mode:0o600});
    if (process.connected) process.disconnect();
  }
});
