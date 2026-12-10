// Shared by the two transport cases. Only receiver observation is test-owned; dispatch goes through DSH.
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {readFile, writeFile} from 'node:fs/promises';
import {syncBuiltinESMExports} from 'node:module';
import {basename, join} from 'node:path';
import {setTimeout as sleep} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';

const {F116_ROOT:root, F116_OUT:out, F116_MODULES:modules, F116_MODE:mode} = process.env;
const home = process.env.HOME;
assert(root && out && modules && process.cwd() === home && home === join(root,'home'), 'use run.sh');
const pins = JSON.parse(await readFile(join(out,'preflight.json'),'utf8'));
assert.equal(pins.mode, mode);
const example = join(root,'sample'), node = process.execPath;
export const env = {root, out, home, example, node, modules, mode};

export async function writeJson(name, value) {
  assert(name === basename(name) && !name.startsWith('.'), 'expected a local evidence filename');
  await writeFile(join(out,name), JSON.stringify(value,null,2)+'\n', {mode:0o600});
}
export async function limit(promise, label, ms = 8000) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('deadline: '+label)), ms);
    })]);
  } finally { clearTimeout(timer); }
}
export async function until(read, predicate, label, ms = 4000) {
  const deadline = performance.now() + ms;
  do {
    const value = await read();
    if (await predicate(value)) return value;
    await sleep(10);
  } while (performance.now() < deadline);
  throw new Error('observation deadline: '+label);
}

// Record what the current configure CLI actually emits, before the Host installs its child-process boundary.
let stdioRow;
if (mode === 'stdio') {
  const argv = [join(example,'configure.mjs'),'--stdio'];
  const made = childProcess.spawnSync(node, argv, {cwd:example, encoding:'utf8', timeout:3000});
  if (made.error) throw made.error;
  await writeJson('configure-stdio.json', {argv, code:made.status, signal:made.signal, stdout:made.stdout, stderr:made.stderr});
  assert.equal(made.status, 0); assert.equal(made.signal, null);
  const [{insert:[row]}] = JSON.parse(made.stdout);
  assert.equal(row.name,'@deepseek-ai/dsh-mcp-client'); assert.equal(row.disabled,true);
  assert.equal(row.config.transport,'stdio'); assert.equal(row.config.command,node);
  assert.deepEqual(row.config.args,[join(example,'cli.mjs'),'--stdio']); assert.equal(row.config.cwd,example);
  stdioRow = row;
}
export function generatedStdio() {
  assert.equal(mode,'stdio'); return structuredClone(stdioRow);
}

// Install the passive observer before context-host applies its stricter allowChild fence. Nothing here
// changes the spawn arguments or grants child access; rejected spawns never invoke the observer.
function observeSpawns(records) {
  const original = childProcess.spawn;
  childProcess.spawn = function(...args) {
    const child = Reflect.apply(original,this,args);
    const watch = event => new Promise(resolve => child.once(event,(code,signal) => resolve({code,signal})));
    const record = {child, get pid() { return child.pid; }, stdinEvents:[], exit:watch('exit'), close:watch('close'), ownerSignals:[]};
    child.stdin?.once('finish',() => record.stdinEvents.push('finish'));
    child.stdin?.once('close',() => record.stdinEvents.push('close'));
    records.push(record);
    return child;
  };
  syncBuiltinESMExports();
  return () => { childProcess.spawn = original; syncBuiltinESMExports(); };
}

export async function startHost({origins = [], allowChild} = {}) {
  const {contextHome, startContextHost} = await import(pathToFileURL(join(root,'host/context-host.mjs')));
  const owned = await contextHome();
  const children = [];
  const restore = allowChild ? observeSpawns(children) : () => {};
  let native, stopping;
  function close() {
    return stopping ??= (async () => {
      try { if (native) await limit(native.close(),'native host shutdown',10000); }
      finally {
        restore();
        for (const rec of children) {
          if (rec.child.exitCode !== null || rec.child.signalCode !== null || !rec.child.pid) continue;
          rec.ownerSignals.push('SIGTERM'); rec.child.kill('SIGTERM');
          try { await limit(rec.close,'owned child stop',1500); }
          catch { rec.ownerSignals.push('SIGKILL'); rec.child.kill('SIGKILL'); await limit(rec.close,'owned child cleanup',1500); }
        }
      }
    })();
  }
  try {
    native = await startContextHost({...owned, allowedOrigins:origins, allowChild});
    const {ctx,rpc} = native;
    const {workspace:{workspaceId}} = await rpc('workspace/create',{request:{path:owned.workspace}});
    const {sessionId} = await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
    const {agent} = await ctx.sessionController.resolveAgent(sessionId);
    return {ctx, agent, tools:agent.ctx.tools, network:native.network, children, sessionId, workspaceId, close};
  } catch (error) { await close(); throw error; }
}

export async function mount(host, config) {
  assert.equal(config.transport,mode);
  if (mode === 'streamable-http') {
    const url = new URL(config.url);
    assert(url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port && url.pathname === '/mcp' &&
      !url.username && !url.password && !url.search && !url.hash);
  }
  const nativeClient = await import(pathToFileURL(pins.runtime['@deepseek-ai/dsh-mcp-client'].entry));
  const fiber = host.ctx.plugin(nativeClient,config);
  try { await limit(Promise.resolve(fiber),'native MCP discovery'); }
  catch (err) { await fiber.dispose(); throw err; }
  return {dispose:() => limit(Promise.resolve(fiber.dispose()),'native MCP disposal')};
}

export async function call(host, publicName, args, signal = AbortSignal.timeout(6000)) {
  const callId = 'mcp_text_'+randomUUID();
  const batch = await limit(host.tools.execute({agent:host.agent,signal,
    calls:[{type:'tool-call',id:callId,name:publicName,arguments:JSON.stringify(args)}]}),'native tool result');
  assert.equal(batch.results.length,1); assert.equal(batch.results[0].callId,callId);
  return {callId,result:batch.results[0].result};
}
