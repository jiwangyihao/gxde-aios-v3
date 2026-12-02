// Real CLI process per operation, pinned Node in an isolated HOME/DSH_HOME from testNode.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { access, mkdir, readFile, readdir, rename, stat, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execute = promisify(execFile);
const cli = fileURLToPath(new URL('../chat-history.mjs', import.meta.url));
const observer = new URL('./observe-archive.mjs', import.meta.url).href;
const original = await readFile(new URL('../fixtures/chat-recovery-v1.json', import.meta.url));
const expected = JSON.parse(original.toString('utf8'));
const sha = data => createHash('sha256').update(data).digest('hex');
const id = sha(original), audit = resolve('archive-test-audit.jsonl'), pids = {};
const home = resolve('dsh'); assert.equal(process.env.DSH_HOME, home);
function invoke(label, ...args) {
  const job = execute(process.execPath, ['--import',observer,cli,...args], {
    env: {...process.env,GXDE_ARCHIVE_TEST_AUDIT:audit}, timeout:4000,
  });
  pids[label] = job.child.pid;
  return job.then(result => result.stdout);
}
const presentError = e => e.code===1 && /already exists; nothing was overwritten/.test(e.stderr);
const sourceDir = resolve('选中的旧目录'), recovery = resolve('恢复副本');
await mkdir(sourceDir); await mkdir(recovery);
const source=join(sourceDir,'chat.json'), away=join(sourceDir,'moved-away.json');
const recovered=join(recovery,'新 chat.json'), editCopy=join(recovery,'可编辑.json');
await writeFile(source, original, {flag:'wx',mode:0o400});
const before=await stat(source,{bigint:true});
const first=JSON.parse(await invoke('import','import',source));
const again=JSON.parse(await invoke('duplicate','import',source));
assert.deepEqual(first,{id,added:true,conversations:3});assert.deepEqual(again,{id,added:false,conversations:3});
assert.ok((await readFile(source)).equals(original));
const after=await stat(source,{bigint:true});assert.equal(after.mtimeNs,before.mtimeNs);assert.equal(after.mode,before.mode);
await rename(source,away);await assert.rejects(access(source),{code:'ENOENT'});

// Nothing running from either import remains. No frontend, native engine, model or server is started.
const coldList=JSON.parse(await invoke('coldList','list'));assert.deepEqual(coldList,[id]);
const viewBytes=Buffer.from(await invoke('coldShow','show',id));const view=JSON.parse(viewBytes.toString('utf8'));
assert.deepEqual(view,expected);assert.ok(!viewBytes.equals(original),'show is a decoded view, not the recovery source');
const groups=[{ owner:'Chat', sessions:view.conversations }, ...view.workspaces.map(w=>({owner:w.path,sessions:w.sessions}))];
const ownership=groups.map(({owner,sessions})=>({owner,ids:sessions.map(s=>s.id),titles:sessions.map(s=>s.title),roles:sessions.map(s=>s.messages.map(m=>m.role))}));
assert.deepEqual(ownership.map(g=>g.owner),['Chat','/legacy/a/工程','/legacy/b/工程']);
for(const group of ownership){assert.deepEqual(group.ids,['old-42']);assert.deepEqual(group.titles,['同名对话']);}
assert.deepEqual(ownership.map(g=>g.roles[0]),[['system','user','assistant'],['user','assistant'],['user','assistant']]);
const replyA=groups[1].sessions[0].messages[1], replyB=groups[2].sessions[0].messages[1];
assert.deepEqual(replyA.parts.map(p=>p.type),['tool','text']);assert.equal(replyA.parts[0].status,'completed');
assert.equal(replyB.parts[0].status,'pending');assert.equal(replyB['x-history'].approval.decision,'allow-once');

await assert.rejects(invoke('missingArgument','restore',id),e=>e.code===2&&e.stderr.includes('<new-file>'));
const existing=join(recovery,'existing.json'), sentinel=Buffer.from('user-owned target\n');
await writeFile(existing,sentinel,{flag:'wx'});
await assert.rejects(invoke('existing','restore',id,existing),presentError);assert.ok((await readFile(existing)).equals(sentinel));
const race=await Promise.allSettled([invoke('restoreA','restore',id,recovered),invoke('restoreB','restore',id,recovered)]);
const wins=race.filter(r=>r.status==='fulfilled'), losses=race.filter(r=>r.status==='rejected');
assert.equal(wins.length,1);assert.equal(losses.length,1);assert.ok(presentError(losses[0].reason));
assert.deepEqual(JSON.parse(wins[0].value),{id,bytes:original.length});
const output=await readFile(recovered);assert.ok(output.equals(original));
assert.deepEqual(JSON.parse(await invoke('restoreEditable','restore',id,editCopy)),{id,bytes:original.length});
const edited=Buffer.from('user edited this independent copy');await writeFile(editCopy,edited);
assert.deepEqual(JSON.parse(await invoke('afterEdit','show',id)),expected);

// Put the user-owned file back only after the cold recovery has succeeded.
await rename(away,source);
await invoke('forget','forget',id);assert.deepEqual(JSON.parse(await invoke('empty','list')),[]);
assert.ok((await readFile(source)).equals(original));assert.ok((await readFile(recovered)).equals(original));
assert.ok((await readFile(existing)).equals(sentinel));assert.ok((await readFile(editCopy)).equals(edited));
const absent=join(recovery,'after-forget.json');await assert.rejects(invoke('forgotten','restore',id,absent));
await assert.rejects(access(absent),{code:'ENOENT'});
assert.deepEqual((await readdir(recovery)).sort(),['新 chat.json','可编辑.json','existing.json'].sort());
const observations=(await readFile(audit,'utf8')).trim().split('\n').map(line=>JSON.parse(line));
assert.deepEqual(observations.map(x=>x.pid).sort((a,b)=>a-b),Object.values(pids).sort((a,b)=>a-b));
const activity=Object.fromEntries(['sockets','http','fetch','children'].map(k=>[k,observations.reduce((n,r)=>n+r[k],0)]));
assert.deepEqual(activity,{sockets:0,http:0,fetch:0,children:0});
const homeEntries=(await readdir(home)).sort();assert.deepEqual(homeEntries,['gxde']);
assert.deepEqual((await readdir(join(home,'gxde'))).sort(),['host-id','legacy-chat']);
console.log(JSON.stringify({fixture:'chat-recovery-v1.json',first,duplicate:again,coldList,ownership,
  sourceBytes:original.length,restoredBytes:output.length,sourceSha256:id,restoredSha256:sha(output),byteIdentical:output.equals(original),
  decodedViewByteIdentical:viewBytes.equals(original),sourceUnchangedOnImport:before.mtimeNs===after.mtimeNs&&before.mode===after.mode,
  race:{published:wins.length,refused:losses.length},sourceAndCopiesSurviveForget:true,observedProcesses:pids,activity,homeEntries}));
