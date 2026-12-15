// Runs only inside f121-companion.sh. The model is synthetic; the editor,
// extension host, ACP session, approvals and file edits are the installed ones.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readFile, readdir, readlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { createInterface } from 'node:readline';
import { chromium } from '/opt/gxde-aios/libexec/gxde-aios/host/node_modules/playwright-core/index.mjs';

const host = '/opt/gxde-aios/libexec/gxde-aios/host';
assert.equal(process.cwd(), '/work');
assert.equal(process.getuid(), 1000);
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
for (const ns of ['net', 'pid']) assert.notEqual(await readlink(`/proc/self/ns/${ns}`), process.env[`F121_OUTER_${ns.toUpperCase()}`]);
const folders = [{ name: 'Orchid-A', path: 'A' }, { name: 'Cedar-B', path: 'B' }];
const expected = { A: 'A-original', B: 'B-original' };
const save = (file, value) => writeFile(file, JSON.stringify(value), { flag: 'wx', mode: 0o600 });
await save('pair.code-workspace', { folders });
for (const [root, text] of Object.entries(expected)) await writeFile(`${root}/note.txt`, text + '\n', { flag: 'wx' });
async function checkFiles() {
  for (const [root, text] of Object.entries(expected)) assert.equal(await readFile(`${root}/note.txt`, 'utf8'), text + '\n');
}
await save('user/User/keybindings.json', [{ key: 'ctrl+alt+h', command: 'gxdeAIOS.ask' }]);
await save('user/User/settings.json', {
  'telemetry.telemetryLevel': 'off', 'update.mode': 'none', 'extensions.autoCheckUpdates': false,
  'extensions.autoUpdate': false, 'workbench.startupEditor': 'none', 'window.restoreWindows': 'none',
  'workbench.tips.enabled': false, 'git.enabled': false, 'editor.minimap.enabled': false,
  'window.dialogStyle': 'custom', 'workbench.colorTheme': 'Default Light Modern',
});
const route = { provider: 'owned-f121', model: 'f121-local' };
const plans = [], errors = [];
let active;
const model = createServer(async (req, res) => {
  try {
    assert.equal(req.method, 'POST');
    assert.equal(req.url, '/v1/chat/completions');
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    assert.equal(body.model, route.model);
    assert.equal(body.stream, true);
    const { root, tag, marker, allow } = active;
    const prompts = body.messages.filter(m => m.role === 'user' && JSON.stringify(m.content).includes('F121-'));
    assert.equal(prompts.length, 1);
    assert.ok(JSON.stringify(prompts[0].content).includes(marker));
    const results = body.messages.filter(m => m.role === 'tool').map(m => JSON.stringify(m.content));
    const step = active.calls++;
    assert.equal(results.length, step);
    const tools = body.tools.map(t => t.function.name);
    let delta = { role: 'assistant' }, finish = 'stop';
    if (step < 2) {
      const name = step ? 'edit' : 'read';
      assert.ok(tools.includes(name));
      const args = { file_path: 'note.txt' };
      if (step) {
        assert.ok(results[0].includes(`/work/${root}/note.txt`) && results[0].includes(`${root}-original`), 'wrong read target');
        delta.content = `F121 proposal ${tag}\n`;
        Object.assign(args, { old_string: `${root}-original`, new_string: `${root}-${tag}`,
          sandbox_permissions: 'workspace-write', justification: `Change only ${root}/note.txt.` });
      }
      delta.tool_calls = [{ index: 0, id: `call_${tag}_${name}`, type: 'function', function: { name, arguments: JSON.stringify(args) } }];
      finish = 'tool_calls';
    } else {
      assert.equal(step, 2);
      if (allow) assert.ok(results[1].includes(`/work/${root}/note.txt`) && results[1].includes('updated successfully'));
      else assert.match(results[1], /user rejected/i);
      // ACP forwards committed messages, not individual model deltas. Keep the
      // command busy after approval while the editor displays the edit proposal.
      await active.finish.promise;
      delta.content = `F121 completed ${tag}`;
    }
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const [part, reason] of [[delta, null], [{}, finish]]) {
      res.write('data: ' + JSON.stringify({ id: `reply-${tag}-${step}`, object: 'chat.completion.chunk',
        created: Math.floor(Date.now() / 1000), model: route.model, choices: [{ index: 0, delta: part, finish_reason: reason }] }) + '\n\n');
    }
    res.end('data: [DONE]\n\n');
    console.log(marker, step === 0 ? 'read' : step === 1 ? 'edit' : 'tool result');
  } catch (error) {
    errors.push(error);
    console.error('Model observation:', error.message.slice(0, 240));
    res.writeHead(400).end();
  }
});
model.listen(0, '127.0.0.1');
await once(model, 'listening');
await save('dsh/cordis.patch.yml', [
  { id: 'llm-pi-ai', config: { providers: { [route.provider]: { api: 'openai-completions',
    apiKeyEnv: 'F121_LOCAL_MODEL', baseURL: `http://127.0.0.1:${model.address().port}/v1`,
    models: [{ id: route.model, name: route.model, input: ['text'], contextWindow: 65536, maxTokens: 256 }],
    timeoutMs: 8000, retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
  { id: 'agent-default-model', config: route }, { id: 'acp', config: route },
  { id: 'session-title-llm', disabled: true },
]);

async function owner(root) {
  const owners = [];
  for (const pid of await readdir('/proc')) {
    if (!/^\d+$/.test(pid)) continue;
    const dir = `/proc/${pid}`;
    try {
      if (await readlink(`${dir}/exe`) !== `${host}/node_modules/node/bin/node`) continue;
      const args = (await readFile(`${dir}/cmdline`, 'utf8')).split('\0');
      if (args[1] !== `${host}/node_modules/@deepseek-ai/dsh/lib/bin.js` || args[2] !== 'acp') continue;
      assert.equal(await readlink(`${dir}/cwd`), `/work/${root}`);
      owners.push(pid);
    } catch (e) { if (e.code !== 'ENOENT') throw e; }
  }
  assert.equal(owners.length, 1, 'expected one GXDE packaged DSH ACP child');
  console.log('DSH owner', owners[0], root);
  return owners[0];
}

const code = spawn('/ide/code', ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', '--disable-workspace-trust',
  '--disable-updates', '--disable-telemetry', '--disable-crash-reporter', '--disable-sync', '--skip-welcome',
  '--skip-release-notes', '--password-store=basic', '--user-data-dir=/work/user', '--extensions-dir=/work/extensions',
  '--locale=en', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', '/work/pair.code-workspace'],
{ stdio: ['ignore', 'ignore', 'pipe'], env: { ...process.env, F121_LOCAL_MODEL: randomUUID() } });
const exited = once(code, 'exit');
const debug = Promise.withResolvers();
createInterface({ input: code.stderr }).on('line', line => {
  const url = line.match(/DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser\/[\w-]+)/);
  if (url) debug.resolve(url[1]);
});
let browser, page;
try {
  browser = await chromium.connectOverCDP(await Promise.race([debug.promise, exited.then(() => { throw Error('Editor exited before startup'); })]));
  const context = browser.contexts()[0];
  const candidates = context.pages();
  const ready = async tab => {
    await tab.waitForURL(/workbench\.html/, { timeout: 16000, waitUntil: 'domcontentloaded' });
    return tab;
  };
  page = await Promise.any([...candidates.map(ready), context.waitForEvent('page', { timeout: 16000 }).then(ready)]);
  page.setDefaultTimeout(11000);
  await page.locator('.monaco-workbench').waitFor();
  const picker = page.locator('.quick-input-widget:visible');
  const busy = page.locator('.statusbar-item').getByText('GXDE AIOS 正在处理提问', { exact: true });
  for (const [root, tag, allow] of [['A', 'reject', false], ['B', 'accepted', true], ['A', 'return', false]]) {
    const marker = `F121-${root}-${tag}`;
    active = { root, tag, marker, allow, calls: 0, finish: Promise.withResolvers() };
    plans.push(active);
    await page.keyboard.press('Control+Alt+h');
    await picker.getByText(folders.find(f => f.path === root).name, { exact: true }).first().click();
    await picker.getByText(`工作区：/work/${root}`, { exact: false }).first().waitFor();
    await page.keyboard.insertText(`${marker} Read note.txt and propose replacing ${root}-original with ${root}-${tag}.`);
    await page.keyboard.press('Enter');
    const dialog = page.locator('.monaco-dialog-box:visible');
    await dialog.getByText('允许修改 note.txt？', { exact: true }).waitFor();
    assert.ok((await dialog.innerText()).includes(`/work/${root}`));
    const diff = page.locator('.monaco-diff-editor:visible').last();
    await diff.getByText(`${root}-original`, { exact: true }).first().waitFor();
    await diff.getByText(`${root}-${tag}`, { exact: true }).first().waitFor();
    const pid = await owner(root);
    await busy.waitFor();
    await checkFiles();
    await page.screenshot({ path: `/out/${tag}-preview.png` });
    await dialog.getByText(allow ? '仅允许一次' : '拒绝', { exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await page.getByText(`F121 proposal ${tag}`, { exact: false }).last().waitFor();
    assert.ok(await busy.isVisible(), 'proposal text must not release the command');
    assert.equal(await readlink(`/proc/${pid}/exe`), `${host}/node_modules/node/bin/node`);
    active.finish.resolve();
    await page.getByText(`F121 completed ${tag}`, { exact: false }).last().waitFor();
    await busy.waitFor({ state: 'hidden' });
    await assert.rejects(readlink(`/proc/${pid}/exe`), { code: 'ENOENT' });
    console.log(marker, 'reply while busy, ACP exited, command released');
    if (allow) expected[root] = `${root}-${tag}`;
    await checkFiles();
    assert.equal(active.calls, 3);
    assert.deepEqual(errors, []);
    console.log('PASS', marker, allow ? 'allow once' : 'reject', expected);
  }
  await page.keyboard.press('Control+q');
  assert.deepEqual(await exited, [0, null]);
  await checkFiles();
  assert.deepEqual(plans.map(p => p.calls), [3, 3, 3]);
  console.log('PASS: packaged DSH, native VS Code diff, A reject / B allow once / A reject, editor exit 0');
} catch (error) {
  if (page && !page.isClosed()) {
    await page.screenshot({ path: '/out/failure.png' });
    console.error((await page.locator('body').innerText()).slice(-1350));
  }
  throw errors[0] ?? error;
} finally {
  if (code.exitCode === null && code.signalCode === null) code.kill();
  await browser?.close();
  model.closeAllConnections();
  model.close();
}
