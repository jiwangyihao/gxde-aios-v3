// F105: exercise the installed preset, not an emulated project-memory index.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import { join, normalize } from 'node:path';
import { rgPath } from '@vscode/ripgrep';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const file = 'AGENTS.md', projects = ['A','B'];
const projectPrefix = 'F105_PROJECT_', sharedPrefix = 'F105_SHARED_';
const pattern = '^' + projectPrefix;
const tokens = (text, prefix) => [...new Set(text.match(new RegExp(prefix + '[0-9a-f-]{36}', 'g')) ?? [])];
const digest = text => createHash('sha1').update(text).digest('hex'); // DSH's source.changes digest, not an authorization token.
let stage = 'home';

async function main() {
  const [mode, ...rest] = process.argv.slice(2);
  assert.ok(['write','reopen'].includes(mode) && rest.length === 0);
  const root = await contextHome(mode === 'write' ? 'restartable' : 'reopen');
  const dirs = projects.map(p => join(root.workspace, p)), bin = join(root.home, 'empty-bin');
  if (mode === 'write') {
    await Promise.all([mkdir(bin), ...dirs.map(dir => mkdir(join(dir,'.git'), {recursive:true}))]);
    // Explicit fake user-global preference, in the disposable HOME only. Project data below goes exclusively through native tools.
    await writeFile(join(process.env.DSH_HOME,file), sharedPrefix + randomUUID(), {flag:'wx',mode:0o600});
  }
  process.env.PATH = bin; // no system utilities or user services; let DSH's native scope probe observe real ENOENT.
  const allowedGrepArgs = ['--no-config','--json','--regexp=' + pattern,'--glob=' + file,'--','.'];
  let searches = 0, modelCalls = 0;
  function allowChild(kind, program, args, options) {
    if (!options || options.shell || !Array.isArray(args)) return false;
    if (kind === 'spawnSync' && program === 'systemd-run' && options.env?.PATH === bin) return true;
    if (kind !== 'spawn' || program !== rgPath || !dirs.includes(options.cwd) || args.length !== allowedGrepArgs.length ||
        !args.every((arg,i) => arg === allowedGrepArgs[i])) return false;
    searches++; return true;
  }
  stage = 'boot';
  const host = await startContextHost({...root, allowChild, patches:[{id:'llm-pi-ai',disabled:true}]});
  const {ctx, rpc} = host;
  ctx.on('llm/stream', (_request, next) => { modelCalls++; return next(); }, {prepend:true});
  try {
    const entries = {}, writes = [], reads = [];
    for (const [i,project] of projects.entries()) {
      stage = 'session_' + project;
      const dir = dirs[i];
      const {ref} = await ctx.gxdeWorkspace.openDirectory(dir);
      const {sessionId} = await rpc('session/create',{request:{workspaceId:ref.workspaceId}});
      const {agent} = await ctx.sessionController.resolveAgent(sessionId);
      assert.equal(agent.session.header.cwd,dir);
      assert.equal(ctx.workingDirectory.get(agent.session),dir);
      entries[project] = {project, dir, workspaceId:ref.workspaceId, sessionId, agent};
    }
    async function call(entry,name,args) {
      const id = randomUUID();
      const {results} = await entry.agent.ctx.tools.execute({agent:entry.agent,signal:AbortSignal.timeout(5000),
        calls:[{type:'tool-call',id,name,arguments:JSON.stringify(args)}]});
      assert.ok(results.length === 1 && results[0].callId === id);
      const {result} = results[0]; assert.equal(result.isError,false); return result.value;
    }
    // Subscribe first: an async refresh may finish before or after the tool returns. Read the public projection at the cut, not a timer or a file.
    async function touch(entry,name,marker) {
      stage = name + '_' + entry.project;
      const {dir,sessionId} = entry, control = new AbortController();
      const signal = AbortSignal.any([control.signal,AbortSignal.timeout(5000)]);
      const frames = ctx.sessionController.observeProjections({sessionId},signal)[Symbol.asyncIterator]();
      try {
        assert.equal((await frames.next()).value?.type,'ready');
        const value = await call(entry,name,name === 'write' ? {file_path:file,content:marker} : {file_path:file});
        assert.equal(value.path,join(dir,file));
        if (name === 'read') { assert.equal(value.totalLines,1); assert.equal(value.lines.length,1); marker = value.lines[0].text; }
        else assert.equal(value.after,marker);
        assert.deepEqual(tokens(marker,projectPrefix),[marker]);
        stage = 'inbox_' + name + '_' + entry.project;
        for (;;) {
          const snap = await rpc('session/projections',{request:{sessionId}});
          assert.ok(snap.kind === 'sequenced' && snap.values.workingDirectory === dir);
          const messages = snap.values.inbox?.['next-step']?.filter(m => m.source?.kind === 'agent-instructions') ?? [];
          const body = messages.flatMap(m => m.content.filter(c => c.type === 'text').map(c => c.text)).join('\n');
          if (body.includes(marker)) {
            assert.equal(messages.length,1); const [msg] = messages;
            assert.ok(msg.role === 'user' && msg.source.form === 'instructions');
            const projectMarkers = tokens(body,projectPrefix), sharedMarkers = tokens(body,sharedPrefix);
            assert.deepEqual(projectMarkers,[marker]); assert.equal(sharedMarkers.length,1);
            const changes = msg.source.changes;
            assert.equal(changes.length,2);
            for (const [path,text] of [[file,marker],['$DSH_HOME/' + file,sharedMarkers[0]]]) {
              assert.ok(changes.some(c => c.action === 'set' && c.path === path && c.digest === digest(text)));
            }
            return {value, observation:{project:entry.project,sessionId,marker,projectMarkers,sharedMarker:sharedMarkers[0],
              source:msg.source.kind,paths:changes.map(c => c.path),asOfSeq:snap.asOfSeq}};
          }
          const change = await frames.next(); assert.ok(!change.done && change.value.type === 'projection','Instruction refresh did not arrive');
        }
      } finally { control.abort(); await frames.return?.(); }
    }
    async function writeProject(entry,before) {
      const marker = projectPrefix + randomUUID();
      const {value,observation} = await touch(entry,'write',marker);
      assert.equal(value.operation,before === null ? 'create' : 'update'); assert.equal(value.before,before);
      writes.push({...observation,operation:value.operation}); return marker;
    }
    async function inspect(entry) {
      const {observation} = await touch(entry,'read'); stage = 'grep_' + entry.project;
      // Identical query in both projects, with no counterpart's token or absolute directory supplied.
      const {matches} = await call(entry,'grep',{pattern,include:file,path:'.'});
      assert.equal(matches.length,1); const [hit] = matches;
      assert.equal(normalize(hit.path),file); assert.equal(hit.lineNumber,1); assert.equal(hit.line,observation.marker);
      reads.push({...observation,matches});
    }
    if (mode === 'write') {
      const a1 = await writeProject(entries.A,null); await writeProject(entries.B,null);
      for (const key of ['A','B','A']) await inspect(entries[key]);
      await writeProject(entries.A,a1); // write alone must refresh the active A projection; B's data must not change.
      for (const key of ['B','A']) await inspect(entries[key]);
    } else {
      // Fresh sessions; no old session IDs, expected tokens or write paths are passed by the writer.
      for (const key of ['A','B','A']) await inspect(entries[key]);
    }
    stage = 'finish';
    const ids = Object.fromEntries(projects.map(p => [p,{workspaceId:entries[p].workspaceId,sessionId:entries[p].sessionId}]));
    const identity = {};
    for (const [key,path] of Object.entries({home:root.home,dsh:process.env.DSH_HOME,data:process.env.XDG_DATA_HOME})) {
      const s = await stat(path,{bigint:true}); identity[key] = [String(s.dev),String(s.ino)];
    }
    assert.equal(searches,reads.length); assert.equal(modelCalls,0); assert.equal(host.network.blocked,0);
    return {mode,runtime:process.version,pid:process.pid,hostId:ctx.gxdeWorkspace.hostId,identity,ids,writes,reads,searches,modelCalls,blocked:host.network.blocked};
  } finally { await host.close(); }
}
try { console.log('GXDE_PROJECT_MEMORY ' + JSON.stringify(await main())); }
catch (e) {
  const line = /project-memory-host[.]mjs:(\d+):\d+/.exec(e?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + stage + '_' + (line ?? 'native') + '\n'); process.exitCode=1;
}
