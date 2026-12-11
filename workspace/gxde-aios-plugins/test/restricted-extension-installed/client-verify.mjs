// Installed stock Client acceptance. All mutations below are ordinary user actions or owner CLI calls.
import { constants } from 'node:fs';
import { access, mkdir, mkdtemp, readFile, realpath, rm, stat, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { isAbsolute, join, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const WRITE = 'gxext-f107-a-write';
const MODEL = 'gxext-model';
const HINT = 'Text to write (no attachments)';
const ATTACHMENT = 'f107-client-private.txt';
const TEXT = {
  menu: 'F107 client menu explicit text Ω',
  typed: 'F107 client typed text λ  two spaces',
  attachment: 'F107 client retained attachment draft',
};
const COMPOSER = '[data-composer-input][contenteditable="true"]';
const MENU = '[data-trigger-menu]';
const ID = /^[\w:.-]{1,160}$/;
const digest = value => createHash('sha256').update(value).digest('hex');
const bytes = value => ({ bytes: Buffer.byteLength(value), sha256: digest(value) });
class ClientFailure extends Error {
  constructor(code) { super(code); this.code = code; }
}
function check(value, code) { if (!value) throw new ClientFailure(code); }
async function until(probe, code, milliseconds = 10000) {
  const end = Date.now() + milliseconds;
  do {
    const value = await probe();
    if (value) return value;
    await delay(40);
  } while (Date.now() < end);
  throw new ClientFailure(code);
}

function failureInfo(error, stage, operation, code) {
  const sources = [...String(error?.stack ?? '').matchAll(/\bclient-verify\.mjs:(\d+):(\d+)/g)].slice(0, 6)
    .map(match => ({ file: 'client-verify.mjs', line: Number(match[1]), column: Number(match[2]) }));
  return { stage, operation, code: code ?? (error instanceof ClientFailure ? error.code : 'stock-browser-operation-failed'),
    errorKind: error?.name === 'TimeoutError' ? 'TimeoutError' : 'Error', sources };
}

function networkEvidence(trace, sessionId, secondSessionId) {
  if (!trace) return { available: false };
  return { available: true, ...trace.network, observationError: trace.error, externalRequests: trace.external,
    modelPromptRequests: trace.prompts, catalogNotifications: trace.changes,
    notificationStreams: trace.eventStreams, notificationReady: trace.eventReady, commandApiRequests: trace.calls.length,
    recentCommandApi: trace.calls.slice(-16).map(call => ({
      method: call.method, session: call.args?.agentId === sessionId ? 'A' : call.args?.agentId === secondSessionId ? 'B' : 'other',
      httpStatus: call.status ?? null, responseReceived: call.reply !== undefined,
      rpcSucceeded: call.reply?.result?.ok === true, rpcRejected: call.reply?.result?.ok === false,
      catalogSize: call.method === 'commands/list' && Array.isArray(call.reply?.result?.value) ? call.reply.result.value.length : null,
      knownWriteInput: Object.entries(TEXT).find(([, text]) => call.args?.line === '/' + WRITE + ' ' + text)?.[0] ?? null,
      attachments: Array.isArray(call.args?.submittedAttachments) ? call.args.submittedAttachments.length : null,
    })) };
}

// Read-only, allowlisted DOM diagnostics: no outerHTML, URLs, arbitrary text, input values, or row identifiers.
async function failureDom(page, title, sessionId) {
  if (!page || page.isClosed()) return { available: false, reason: 'page-unavailable' };
  try {
    return await page.locator('body').evaluate((body, target) => {
      const labels = new Set(['Preview Notice', 'Continue', 'Add an API key to get started', 'Configure later',
        'Search sessions', 'Search session names', 'Search results', 'Clear search', 'Model', 'gxext-model',
        'gxext-f107-a-write', 'Trigger suggestions', '/model matches', '/model options', 'Search models…',
        'Send message', 'Text to write (no attachments)', 'Remove file f107-client-private.txt',
        '/gxext-f107-a-write does not accept attachments; remove them first']);
      const roles = new Set(['textbox', 'button', 'tree', 'treeitem', 'listbox', 'option', 'dialog', 'alert', 'status', 'tab', 'tablist']);
      const phases = new Set(['inert', 'plain', 'claimed', 'adjudicating', 'submitting', 'sending']);
      const booleanAttribute = (node, name) => ['true', 'false'].includes(node.getAttribute(name)) ? node.getAttribute(name) : null;
      const nodes = [...body.querySelectorAll('input, textarea, button, [role], [data-composer-input], [data-row-key], [data-trigger-menu]')];
      const controls = nodes.map(node => {
        const rect = node.getBoundingClientRect(), style = getComputedStyle(node);
        const faces = [node.getAttribute('aria-label'), node.getAttribute('placeholder'), node.textContent?.trim()];
        const label = faces.find(face => labels.has(face)) ?? (faces.includes(target.title) ? 'target-session-title' : null);
        const key = node.getAttribute('data-row-key') ?? '';
        const row = { tag: node.tagName.toLowerCase(), role: roles.has(node.getAttribute('role')) ? node.getAttribute('role') : null,
          label, visible: rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none',
          selected: booleanAttribute(node, 'aria-selected'), expanded: booleanAttribute(node, 'aria-expanded'),
          disabled: node.hasAttribute('disabled') || node.getAttribute('aria-disabled') === 'true',
          rowKind: key.startsWith('workspace:') ? 'workspace' : key.startsWith('session:') ? 'session' : null,
          targetSessionRow: key === 'session:' + target.sessionId };
        if (node instanceof HTMLInputElement) {
          row.inputType = ['text', 'search', 'file', 'password', 'checkbox'].includes(node.type) ? node.type : 'other';
          if (label === 'Search session names') row.search = { empty: node.value === '', exactTitle: node.value === target.title };
        }
        if (node.hasAttribute('data-composer-input')) row.composer = {
          editable: node.getAttribute('contenteditable') === 'true',
          phase: phases.has(node.getAttribute('data-phase')) ? node.getAttribute('data-phase') : 'other',
          empty: node.textContent === '', writeTokenPresent: node.textContent?.startsWith('/gxext-f107-a-write') === true,
        };
        return row;
      });
      return { available: true, totalControls: controls.length, controls: controls.slice(0, 160), truncated: controls.length > 160 };
    }, { title, sessionId }, { timeout: 2000 });
  } catch { return { available: false, reason: 'dom-observation-unavailable' }; }
}

// Observe the actual browser transport. Do not route, replace, or invoke any application implementation.
async function observe(context, page, origin) {
  const trace = { calls: [], prompts: 0, changes: 0, eventReady: 0, eventStreams: 0, external: 0, error: false };
  trace.network = { requests: 0, responses: 0, failedRequests: 0, statusCounts: {}, pageErrors: 0, consoleErrors: 0,
    webSockets: 0, socketFramesSent: 0, socketFramesReceived: 0, socketErrors: 0, socketsClosed: 0 };
  page.on('pageerror', () => { trace.network.pageErrors++; });
  page.on('console', message => { if (message.type() === 'error') trace.network.consoleErrors++; });
  context.on('requestfailed', () => { trace.network.failedRequests++; });
  const requests = new WeakMap();
  const pending = new Set();
  const authority = new URL(origin).host;
  const local = parsed => {
    if (!['http:', 'https:', 'ws:', 'wss:'].includes(parsed.protocol)) return true;
    return parsed.host === authority && ['http:', 'ws:'].includes(parsed.protocol);
  };
  context.on('request', request => {
    trace.network.requests++;
    const url = new URL(request.url());
    if (!local(url)) trace.external++;
    const path = url.pathname;
    if (request.method() !== 'POST' || !path.startsWith('/api/')) return;
    if (path === '/api/session/prompt' || path === '/api/subagent/prompt') trace.prompts++;
    if (!['/api/commands/list', '/api/commands/execute'].includes(path)) return;
    try {
      const frame = request.postDataJSON();
      if (frame?.type !== 'client-request' || path !== '/api/' + frame.method) { trace.error = true; return; }
      const call = { method: frame.method, rpcId: frame.rpcId, args: frame.payload?.args };
      trace.calls.push(call); requests.set(request, call);
    } catch { trace.error = true; }
  });
  context.on('response', response => {
    trace.network.responses++;
    const status = response.status();
    trace.network.statusCounts[status] = (trace.network.statusCounts[status] ?? 0) + 1;
    const call = requests.get(response.request());
    if (!call) return;
    const task = (async () => {
      try { call.status = response.status(); call.reply = await response.json(); }
      catch { trace.error = true; }
    })();
    pending.add(task); void task.finally(() => pending.delete(task));
  });
  const cdp = await context.newCDPSession(page);
  const streams = new Set();
  cdp.on('Network.webSocketCreated', event => {
    trace.network.webSockets++;
    if (!local(new URL(event.url))) trace.external++;
  });
  cdp.on('Network.webSocketFrameError', () => { trace.network.socketErrors++; });
  cdp.on('Network.webSocketClosed', () => { trace.network.socketsClosed++; });
  cdp.on('Network.webSocketFrameSent', event => {
    trace.network.socketFramesSent++;
    if (event.response.opcode !== 1) return;
    let frame;
    try { frame = JSON.parse(event.response.payloadData); } catch { return; }
    if (frame.type === 'open' && frame.endpoint === '$events') {
      streams.add(event.requestId + ':' + frame.streamId); trace.eventStreams++;
    }
    if (frame.type === 'open' && ['session/prompt', 'subagent/prompt'].includes(frame.endpoint)) trace.prompts++;
  });
  cdp.on('Network.webSocketFrameReceived', event => {
    trace.network.socketFramesReceived++;
    if (event.response.opcode !== 1) return;
    let frame;
    try { frame = JSON.parse(event.response.payloadData); } catch { return; }
    if (frame.type !== 'item' || !streams.has(event.requestId + ':' + frame.streamId)) return;
    if (frame.value?.type === 'ready') trace.eventReady++;
    if (frame.value?.type === 'emit' && frame.value.event === 'commands/change') trace.changes++;
  });
  await cdp.send('Network.enable');
  return { trace, finish: async () => { await Promise.all(pending); await cdp.detach(); } };
}

/** Run in the coordinator's loopback-only installed Host namespace; never contacts a real user profile. */
export async function verifyClient(context) {
  const { hostRoot, browserExecutable, secondSessionId, title, origin, loginUrl,
    file, fileB, a, b, cli, rpc, events, outputDir, privateDir, report } = context;
  let sessionId=context.sessionId;
  const evidence = { kind: 'installed-stock-composer', status: 'FAIL', cases: [], dom: [], cleanup: {} };
  if (report) report.client = evidence;
  let stage = 'boundary', operation = 'validate-runtime', scratch, browser, page, observation, failure;
  try {
    check(process.platform === 'linux', 'linux-required');
    check(Object.values(networkInterfaces()).flat().every(address => address.internal), 'loopback-only-network-required');
    for (const path of [hostRoot, file, fileB, outputDir, privateDir]) check(typeof path === 'string' && isAbsolute(path), 'absolute-runtime-path-required');
    check(ID.test(sessionId) && ID.test(secondSessionId) && sessionId !== secondSessionId, 'independent-session-identities');
    check(typeof title === 'string' && title.length > 0 && title.length <= 256, 'session-title-required');
    const base = new URL(origin), login = new URL(loginUrl);
    check(base.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(base.hostname) && !!base.port
      && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash, 'loopback-origin-required');
    check(login.origin === base.origin && !login.username && !login.password, 'login-origin-required');
    const privateInfo = await stat(privateDir);
    check(privateInfo.isDirectory() && (privateInfo.mode & 0o077) === 0 && privateInfo.uid === process.getuid(), 'owner-private-directory-required');
    const root = await realpath(hostRoot);
    const installedRequire = createRequire(join(root, 'package.json'));
    const playwrightPath = await realpath(installedRequire.resolve('playwright'));
    check(playwrightPath.startsWith(root + sep), 'installed-playwright-required');
    const { chromium } = installedRequire('playwright');
    const executable = browserExecutable ?? chromium.executablePath();
    check(typeof executable === 'string' && isAbsolute(executable), 'browser-executable-required');
    operation = 'check-browser-executable';
    await access(executable, constants.X_OK);
    check((await stat(executable)).isFile(), 'browser-executable-required');
    scratch = await mkdtemp(join(privateDir, 'f107-client-'));
    for (const leaf of ['home', 'tmp', 'config', 'cache', 'data', 'runtime']) await mkdir(join(scratch, leaf), { mode: 0o700 });

    const snapshot = async () => {
      const [page, B, fileA, otherFile] = await Promise.all([rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:256}}), events('B'), readFile(file), readFile(fileB)]);
      check(!page.hasMore && page.records.every(record=>record.type==='event'),'complete-rendered-session-events');
      const A=page.records.map(record=>record.event);
      for (const rows of [A, B]) {
        check(Array.isArray(rows), 'native-event-array-required');
        check(!rows.some(event => ['turn/start', 'tool/call', 'tool/result'].includes(event.type)), 'zero-model-events');
      }
      return { A: A.filter(event => event.type.startsWith('command/')), B: B.filter(event => event.type.startsWith('command/')), fileA, fileB: otherFile };
    };
    operation = 'launch-persistent-context';
    stage = 'browser-launch';
    browser = await chromium.launchPersistentContext(join(scratch, 'profile'), {
      executablePath: executable, headless: true, chromiumSandbox: false, timeout: 20000,
      viewport: { width: 1440, height: 1000 }, locale: 'en-US', timezoneId: 'UTC', acceptDownloads: false,
      env: {
        HOME: join(scratch, 'home'), TMPDIR: join(scratch, 'tmp'),
        XDG_CONFIG_HOME: join(scratch, 'config'), XDG_CACHE_HOME: join(scratch, 'cache'),
        XDG_DATA_HOME: join(scratch, 'data'), XDG_RUNTIME_DIR: join(scratch, 'runtime'),
        PATH: '/usr/bin:/bin', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', TZ: 'UTC',
      },
      args: ['--no-proxy-server', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--no-first-run'],
    });
    browser.setDefaultTimeout(10000);
    browser.setDefaultNavigationTimeout(20000);
    const version = browser.browser()?.version();
    check(typeof version === 'string' && /^[\d.]+$/.test(version), 'real-chromium-required');
    evidence.browser = { engine: 'chromium', version, headless: true, freshProfile: true, cleanHome: true, loopbackOnly: true };
    check((await browser.cookies()).length === 0, 'fresh-browser-cookies-required');
    stage = 'authentication';
    operation = 'exchange-stock-login';
    // The live authentication URL is never a visible page URL, artifact, trace, or error message.
    const auth = await browser.request.get(login.href, { maxRedirects: 0, timeout: 10000 });
    check([302, 303].includes(auth.status()), 'stock-login-redirect-required');
    const location = auth.headers().location;
    check(typeof location === 'string' && new URL(location, base).origin === base.origin, 'stock-login-local-redirect');
    await auth.dispose();
    check((await browser.cookies(base.origin)).some(cookie => cookie.name.startsWith('dsh-auth-') && cookie.httpOnly), 'stock-http-only-cookie-required');
    operation = 'grant-loopback-network-permission';
    await browser.grantPermissions(['local-network-access'], { origin: base.origin });
    operation = 'observe-stock-page';
    page = browser.pages()[0] ?? await browser.newPage();
    observation = await observe(browser, page, base.origin);
    const { trace } = observation;
    const assertTransport = () => {
      check(!trace.error, 'stock-transport-observation-failed');
      check(trace.external === 0, 'no-external-browser-requests');
      check(trace.prompts === 0, 'zero-model-prompt-requests');
    };
    const executes = () => trace.calls.filter(call => call.method === 'commands/execute');
    const lists = () => trace.calls.filter(call => call.method === 'commands/list' && call.args?.agentId === sessionId);
    const composer = page.locator(COMPOSER);
    const menu = page.locator(MENU);
    const option = label => menu.getByRole('option').filter({ has: page.getByText(label, { exact: true }) });
    const clear = async () => {
      operation = 'focus-composer'; await composer.click();
      operation = 'clear-composer-text'; await composer.press('Control+A'); await composer.press('Backspace');
      operation = 'wait-empty-composer';
      await until(async () => (await composer.textContent()) === '', 'empty-composer-required');
    };
    const dom = async label => {
      operation = 'read-composer-dom-' + label;
      const text = await composer.textContent();
      const row = { case: label, composer: {
        role: await composer.getAttribute('role'), multiline: await composer.getAttribute('aria-multiline'),
        phase: await composer.getAttribute('data-phase'), text: bytes(text ?? ''),
      } };
      check(row.composer.role === 'textbox' && row.composer.multiline === 'true', 'stock-composer-dom-required');
      evidence.dom.push(row); return row;
    };
    const quiet = async (label, before, requestCount, milliseconds = 600) => {
      operation = 'observe-no-effects-' + label;
      const end = Date.now() + milliseconds;
      do {
        assertTransport();
        const current = await snapshot();
        check(JSON.stringify(current.A) === JSON.stringify(before.A) && JSON.stringify(current.B) === JSON.stringify(before.B), label + '-no-native-dispatch');
        check(current.fileA.equals(before.fileA) && current.fileB.equals(before.fileB), label + '-no-file-effect');
        check(executes().length === requestCount, label + '-no-browser-dispatch');
        if (Date.now() >= end) break;
        await delay(75);
      } while (true);
      return { windowMs: milliseconds, commandRequests: 0, nativeEvents: 0, fileA: bytes(before.fileA), fileB: bytes(before.fileB) };
    };
    const checkMenu = async label => {
      operation = 'wait-slash-menu-' + label;
      await menu.waitFor({ state: 'visible' });
      for (const name of ['Model', MODEL, WRITE]) {
        operation = 'wait-menu-option-' + name.toLowerCase();
        await option(name).waitFor({ state: 'visible' });
        check(await option(name).count() === 1, 'unique-visible-command-' + name.toLowerCase());
      }
      const rows = await menu.locator('[role="option"][id^="dsh-slash-option-command-"]').evaluateAll(nodes => nodes.map(node => ({
        id: node.id,
        name: [...node.children].filter(child => child.tagName === 'SPAN').map(child => child.textContent.trim()).find(Boolean),
      })));
      check(rows.length > 0 && new Set(rows.map(row => row.id)).size === rows.length
        && new Set(rows.map(row => row.name)).size === rows.length, 'no-duplicate-command-rows');
      evidence.dom.push({ case: label, menu: { role: 'listbox', label: 'Trigger suggestions', count: rows.length,
        commands: [{ name: '/model', label: 'Model', count: 1 }, { name: '/' + MODEL, count: 1 }, { name: '/' + WRITE, count: 1 }], duplicates: 0 } });
    };
    const submit = async (label, text, gesture) => {
      const before = await snapshot(), count = executes().length;
      operation = 'submit-ui-' + label;
      await gesture();
      operation = 'wait-command-response-' + label;
      const call = await until(() => {
        assertTransport();
        check(executes().length <= count + 1, 'one-command-request-per-submit');
        return executes()[count]?.reply && executes()[count];
      }, label + '-real-command-response');
      check(call.args?.agentId === sessionId && call.args.line === '/' + WRITE + ' ' + text
        && Array.isArray(call.args.submittedAttachments) && call.args.submittedAttachments.length === 0, 'exact-native-ui-request');
      check(call.status === 200 && call.reply.type === 'server-response' && call.reply.rpcId === call.rpcId
        && call.reply.result?.ok === true, 'native-ui-response-envelope');
      const value = call.reply.result.value;
      check(ID.test(value?.commandId) && value.result?.kind === 'success' && typeof value.result.text === 'string' && value.result.text.length > 0, 'native-ui-command-success');
      operation = 'wait-native-events-' + label;
      const after = await until(async () => {
        const current = await snapshot();
        return current.A.some(event => event.type === 'command/done' && event.data?.commandId === value.commandId) && current;
      }, label + '-native-event-settlement');
      const added = after.A.slice(before.A.length);
      check(JSON.stringify(after.A.slice(0, before.A.length)) === JSON.stringify(before.A)
        && JSON.stringify(after.B) === JSON.stringify(before.B), 'independent-session-events');
      check(added.length === 2 && added[0].type === 'command/run' && added[1].type === 'command/done'
        && added.every(event => event.data?.commandId === value.commandId) && added[0].seq < added[1].seq, 'one-native-run-done-pair');
      check(added[0].data.name === WRITE && !Object.hasOwn(added[0].data, 'args') && added[0].data.source?.kind === 'user'
        && added[1].data.kind === 'success' && added[1].data.text === value.result.text, 'exact-native-command-events');
      operation = 'check-file-effect-' + label;
      check(after.fileA.equals(Buffer.from(text)) && after.fileB.equals(before.fileB), 'exact-ui-file-effect');
      await until(async () => (await composer.textContent()) === '', 'successful-draft-consumed');
      // A provisional conversation keeps its hero until the first model turn. Verify the browser's
      // native response, run/done pair, cleared draft and file bytes independently of result layout.
      const resultVisible = await page.getByText(value.result.text, {exact:true}).first().isVisible();
      const result = { case: label, route: 'stock-composer', name: WRITE, input: bytes(text), commandId: value.commandId,
        events: added.map(event => ({ type: event.type, seq: event.seq })), result: bytes(value.result.text),
        fileA: { ...bytes(after.fileA), exactMatch: true }, fileB: { ...bytes(after.fileB), unchanged: true }, resultVisible };
      evidence.cases.push(result); await dom(label); return result;
    };

    stage = 'onboarding';
    operation = 'install-normal-onboarding-actions';
    const welcome = page.getByRole('dialog', { name: 'Preview Notice', exact: true });
    const models = page.getByRole('dialog', { name: 'Add an API key to get started', exact: true });
    const onboarding = { previewNotice: false, configuredLater: false };
    await page.addLocatorHandler(welcome, async () => {
      const previousOperation = operation;
      operation = 'acknowledge-preview-notice';
      await welcome.getByRole('button', { name: 'Continue', exact: true }).click();
      onboarding.previewNotice = true;
      operation = previousOperation;
    }, { times: 1 });
    await page.addLocatorHandler(models, async () => {
      const previousOperation = operation;
      operation = 'choose-configure-later';
      await models.getByRole('button', { name: 'Configure later', exact: true }).click();
      onboarding.configuredLater = true;
      operation = previousOperation;
    }, { times: 1 });
    operation = 'navigate-stock-origin';
    await page.goto(base.origin + '/', { waitUntil: 'domcontentloaded' });
    evidence.onboarding = onboarding;

    stage = 'session-selection';
    // A renamed blank is not searchable in the stock sidebar. The public workspace picker
    // reuses the sole blank session in the selected workspace; verify its real ID after the click.
    operation = 'open-workspace-picker';
    const workspaceChip = page.getByRole('button', {name:'Choose workspace',exact:true});
    await workspaceChip.click();
    operation = 'choose-owned-workspace';
    const workspaceOption=page.getByRole('menu').getByText('workspace',{exact:true});
    await workspaceOption.waitFor({state:'visible'});
    check(await workspaceOption.count()===1,'one-owned-workspace-option');
    await workspaceOption.click();
    operation = 'bind-rendered-session';
    const selected=page.locator('[role="treeitem"][data-row-key^="session:"][aria-selected="true"]');
    await selected.waitFor({state:'visible'});
    check(await selected.count()===1,'one-current-session');
    sessionId=(await selected.getAttribute('data-row-key')).slice('session:'.length);
    check(ID.test(sessionId)&&sessionId!==secondSessionId,'distinct-visible-session');
    operation = 'wait-visible-composer';
    await composer.waitFor({state:'visible'});
    await until(()=>lists().some(call=>call.reply?.result?.ok===true),'rendered-session-native-catalog');
    evidence.session={source:'stock workspace picker',sessionId,peerSessionId:secondSessionId,nativeCatalogMatchesRenderedRow:true};
    const initial=await snapshot();
    await clear();

    stage = 'slash-list';
    operation = 'type-slash-menu';
    await composer.pressSequentially('/');
    await checkMenu('initial-slash-list');
    operation = 'wait-stock-command-catalog';
    const catalogCall = await until(() => lists().find(call => call.reply), 'browser-native-catalog-response');
    check(catalogCall.status === 200 && catalogCall.reply.type === 'server-response' && catalogCall.reply.rpcId === catalogCall.rpcId
      && catalogCall.reply.result?.ok === true && Array.isArray(catalogCall.reply.result.value), 'stock-catalog-envelope');
    const catalog = catalogCall.reply.result.value;
    check(new Set(catalog.map(row => row.name)).size === catalog.length, 'unique-host-catalog');
    check(catalog.filter(row => row.name === MODEL).length === 1 && !catalog.some(row => row.name === 'model'), 'client-model-not-shadowed');
    const write = catalog.filter(row => row.name === WRITE);
    check(write.length === 1 && write[0].input?.hint === HINT && write[0].input.attachments !== true, 'plain-text-write-descriptor');
    const stableChanges = trace.changes, stableLists = lists().length, stableStreams = trace.eventStreams;
    await quiet('slash-list', initial, 0);
    check(trace.changes === stableChanges, 'no-spurious-list-notifications');
    await composer.press('Escape'); await clear();
    operation = 'idempotent-owner-enable';
    for (const fixture of [a, b]) await cli('client-idempotent-enable-' + (fixture === a ? 'a' : 'b'), ['enable', fixture.id, fixture.digest]);
    await composer.pressSequentially('/'); await checkMenu('reopened-slash-list');
    await quiet('reopened-list', initial, 0);
    check(trace.changes === stableChanges && lists().length === stableLists, 'no-duplicate-list-notifications');

    stage = 'native-model-picker';
    operation = 'click-native-model-menu';
    await option('Model').click();
    const picker = page.locator('[aria-label="/model options"]');
    operation = 'wait-native-model-picker';
    await picker.waitFor({ state: 'visible' });
    await picker.getByPlaceholder('Search models…', { exact: true }).waitFor({ state: 'visible' });
    check(await picker.count()===1,'one-native-model-picker');
    evidence.dom.push({ case:'native-model-picker',label:'/model options',search:'Search models…',optionCount:await picker.getByRole('option').count() });
    evidence.cases.push({ case: 'native-model-picker', ...(await quiet('model-picker', initial, 0)), nativePicker: true });
    operation = 'dismiss-native-model-picker';
    await page.getByPlaceholder('Search models…', { exact: true }).press('Escape');
    await picker.waitFor({ state: 'hidden' });
    await clear();

    stage = 'menu-claim';
    await composer.pressSequentially('/'); await checkMenu('write-menu');
    const claimBefore = await snapshot(), claimRequests = executes().length;
    operation = 'click-write-menu';
    await option(WRITE).click();
    await menu.waitFor({ state: 'hidden' });
    operation = 'wait-write-draft-claim';
    await until(async () => await composer.getAttribute('data-phase') === 'claimed'
      && await composer.textContent() === '/' + WRITE + ' ', 'menu-pick-claims-draft');
    const claim = await dom('menu-claim');
    operation = 'read-visible-write-hint';
    claim.composer.hint = await composer.evaluate(node => getComputedStyle(node).getPropertyValue('--dsh-composer-hint').trim());
    check(claim.composer.hint === JSON.stringify(HINT), 'visible-write-input-hint');
    evidence.cases.push({ case: 'menu-claim', ...(await quiet('menu-claim', claimBefore, claimRequests)), draftOnly: true });

    stage = 'menu-submit';
    operation = 'type-menu-write-arguments';
    await composer.press('Control+End'); await composer.pressSequentially(TEXT.menu);
    check(await composer.textContent() === '/' + WRITE + ' ' + TEXT.menu, 'explicit-menu-draft-text');
    await submit('menu-submit', TEXT.menu, () => page.getByRole('button', { name: 'Send message', exact: true }).click());

    stage = 'typed-submit';
    await clear();
    operation = 'type-full-write-command'; await composer.pressSequentially('/' + WRITE + ' ' + TEXT.typed);
    await until(async () => await composer.getAttribute('data-phase') === 'claimed', 'typed-command-claims-input');
    operation = 'check-full-write-draft';
    check(await composer.textContent() === '/' + WRITE + ' ' + TEXT.typed, 'full-typed-command-draft');
    await submit('typed-submit', TEXT.typed, () => composer.press('Enter'));

    stage = 'attachment-intake';
    await clear();
    operation = 'locate-genuine-file-input';
    const upload = page.locator('[data-composer-card] input[type="file"]');
    check(await upload.count() === 1 && await upload.isEnabled(), 'genuine-composer-file-input');
    const attachment = Buffer.from('F107 synthetic private attachment; never a model prompt.\n');
    const attachmentPath = join(scratch, ATTACHMENT);
    operation = 'create-private-attachment';
    await writeFile(attachmentPath, attachment, { mode: 0o600, flag: 'wx' });
    operation = 'upload-genuine-file-input';
    await upload.setInputFiles(attachmentPath);
    const remove = page.getByRole('button', { name: 'Remove file ' + ATTACHMENT, exact: true });
    operation = 'wait-visible-attachment';
    await remove.waitFor({ state: 'visible' });
    operation = 'type-attachment-write-draft';
    await composer.click(); await composer.pressSequentially('/' + WRITE + ' ' + TEXT.attachment);
    const send = page.getByRole('button', { name: 'Send message', exact: true });
    operation = 'wait-attachment-upload-settlement';
    await until(() => send.isEnabled(), 'genuine-attachment-upload-settled');
    stage = 'attachment-refusal';
    const attachmentBefore = await snapshot(), attachmentRequests = executes().length;
    operation = 'submit-attachment-draft';
    await send.click();
    const refusal = '/' + WRITE + ' does not accept attachments; remove them first';
    operation = 'wait-attachment-refusal-notice';
    await page.getByText(refusal, { exact: true }).waitFor({ state: 'visible' });
    check(await remove.isVisible() && await composer.textContent() === '/' + WRITE + ' ' + TEXT.attachment, 'refused-draft-and-attachment-retained');
    const refusedDom = await dom('attachment-refusal');
    refusedDom.attachment = { name: ATTACHMENT, ...bytes(attachment), retained: true };
    refusedDom.notice = refusal;
    evidence.cases.push({ case: 'attachment-refusal', ...(await quiet('attachment-refusal', attachmentBefore, attachmentRequests)),
      draftRetained: true, attachmentRetained: true, noticeObserved: true });

    stage = 'attachment-recovery';
    operation = 'remove-attachment-normally';
    await remove.click(); await remove.waitFor({ state: 'hidden' });
    check(await composer.textContent() === '/' + WRITE + ' ' + TEXT.attachment, 'retained-draft-after-removal');
    await submit('attachment-recovery', TEXT.attachment, () => composer.press('Enter'));
    operation = 'check-total-native-effects';
    const final = await snapshot();
    check(executes().length === 3 && final.A.length === initial.A.length + 6
      && JSON.stringify(final.B) === JSON.stringify(initial.B) && final.fileB.equals(initial.fileB), 'exact-total-ui-effects');
    await quiet('final-settlement', final, 3);
    check(trace.changes === stableChanges && lists().length === stableLists && trace.eventStreams === stableStreams
      && trace.network.socketsClosed===0, 'no-duplicate-list-notifications-or-reconnects');
    assertTransport();
    evidence.transport = { observer: 'playwright-http-and-cdp-websocket', commandRequests: 3, modelPromptRequests: trace.prompts,
      notificationStreams: trace.eventStreams, stableCatalogNotifications: trace.eventReady ? trace.changes - stableChanges : null,
      redundantCatalogRequests: lists().length - stableLists, externalRequests: trace.external };
    evidence.final = { fileA: bytes(final.fileA), fileB: bytes(final.fileB), nativeCommandEvents: 6, modelEvents: 0 };
  } catch (error) {
    failure = failureInfo(error, stage, operation);
    failure.network = networkEvidence(observation?.trace, sessionId, secondSessionId);
    failure.dom = await failureDom(page, title, sessionId);
  } finally {
    if (observation) {
      try { await observation.finish(); }
      catch (error) { failure ??= failureInfo(error, 'cleanup', 'detach-browser-observer', 'browser-observer-cleanup-failed'); }
    }
    if (browser) {
      try { await browser.close(); evidence.cleanup.browserClosed = true; }
      catch (error) { evidence.cleanup.browserClosed = false; failure ??= failureInfo(error, 'cleanup', 'close-browser', 'browser-close-failed'); }
    } else evidence.cleanup.browserClosed = true;
    if (scratch && evidence.cleanup.browserClosed) {
      try { await rm(scratch, { recursive: true }); evidence.cleanup.profileRemoved = true; }
      catch (error) { evidence.cleanup.profileRemoved = false; failure ??= failureInfo(error, 'cleanup', 'remove-private-profile', 'private-profile-cleanup-failed'); }
    }
  }
  if (failure) {
    failure.network ??= networkEvidence(observation?.trace, sessionId, secondSessionId);
    evidence.failure = failure;
    try {
      const artifact = Buffer.from(JSON.stringify(evidence, null, 2) + '\n');
      await writeFile(join(outputDir, 'client-failure-evidence.json'), artifact, { mode: 0o600, flag: 'wx' });
      evidence.artifact = { file: 'client-failure-evidence.json', ...bytes(artifact) };
    } catch { failure.evidenceWriteFailed = true; }
    const source = failure.sources[0];
    const location = source ? source.file + ':' + source.line + ':' + source.column : 'client-verify.mjs';
    throw Object.assign(new Error('F107_CLIENT_' + failure.stage + ':' + failure.code + ' operation=' + failure.operation + ' source=' + location),
      { code: 'F107_CLIENT', stage: failure.stage, operation: failure.operation, sources: failure.sources });
  }
  evidence.status = 'PASS';
  try {
    const artifact = Buffer.from(JSON.stringify(evidence, null, 2) + '\n');
    await writeFile(join(outputDir, 'client-dom-evidence.json'), artifact, { mode: 0o600, flag: 'wx' });
    evidence.artifact = { file: 'client-dom-evidence.json', ...bytes(artifact) };
  } catch (error) {
    evidence.status = 'FAIL'; evidence.failure = failureInfo(error, 'evidence', 'write-private-dom-evidence', 'private-evidence-write-failed');
    throw Object.assign(new Error('F107_CLIENT_evidence:private-evidence-write-failed'),
      { code: 'F107_CLIENT', stage: 'evidence', operation: 'write-private-dom-evidence', sources: evidence.failure.sources });
  }
  return evidence;
}
