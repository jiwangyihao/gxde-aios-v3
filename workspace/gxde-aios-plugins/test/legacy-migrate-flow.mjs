// Each import/list runs the production CLI in a distinct pinned Node process. The outer testNode owns HOME/DSH_HOME.
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {createHash} from 'node:crypto';
import {chmod,copyFile,mkdir,readFile,stat,symlink,writeFile} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify,isDeepStrictEqual} from 'node:util';
import {Context} from '@deepseek-ai/cordis';
const [kind,traceOption]=process.argv.slice(2);assert.ok(kind==='staging'||kind==='todo');
const trace=traceOption==='--trace', run=promisify(execFile), cli=fileURLToPath(new URL('../scripts/legacy-migrate.mjs',import.meta.url));
const observer=new URL('../packages/workspace/test/observe-archive.mjs',import.meta.url).href;
const root=process.cwd(),audit=join(root,'cli-activity.jsonl'),sourceDir=join(root,'explicit-old-data');await mkdir(sourceDir);
const hash=b=>createHash('sha256').update(b).digest('hex');
async function footprint(p){const s=await stat(p,{bigint:true});return {sha256:hash(await readFile(p)),mtimeNs:String(s.mtimeNs),mode:Number(s.mode),bytes:Number(s.size)}}
async function cmd(label,args,exit=0,traceFiles=false){
  const before=existsSync(audit)?(await readFile(audit,'utf8')).trim().split('\n').length:0;
  const cliArgs=['--import',observer,cli,...args], logfile=join(root,label+'.strace');
  const tracing=trace&&traceFiles;
  const executable=tracing?'strace':process.execPath;
  const argv=tracing?['-f','-qq','-s','512','-e','trace=%file,%network,execve','-o',logfile,'--',process.execPath,...cliArgs]:cliArgs;
  let out,err,code=0;
  try {({stdout:out,stderr:err}=await run(executable,argv,{cwd:root,env:{...process.env,GXDE_ARCHIVE_TEST_AUDIT:audit},timeout:6000}));}
  catch(e){if(typeof e.code!=='number')throw e;code=e.code;out=e.stdout;err=e.stderr;}
  assert.equal(code,exit, label+': '+err+' '+out);
  const logs=(await readFile(audit,'utf8')).trim().split('\n').map(s=>JSON.parse(s));assert.equal(logs.length,before+1);
  const metrics=logs.at(-1);assert.deepEqual([metrics.sockets,metrics.http,metrics.fetch,metrics.children],[0,0,0,0]);
  return {data:out.trim()?JSON.parse(out):undefined,error:err,pid:metrics.pid,exit:code,syscalls:tracing?await readFile(logfile,'utf8'):null};
}
async function mounted(entry,fn){
  const ctx=new Context();try {await ctx.plugin(await import(entry),{});return await fn(ctx);}finally{await ctx.fiber.dispose();}
}
const targetFlags=['--workspace','workspace-a'],stageFlags=[...targetFlags,'--session','session-a'];
const userScope=hostId=>({hostId,workspaceId:'workspace-a',sessionId:null});
const stageScope=hostId=>({...userScope(hostId),sessionId:'session-a'});
const file=footprint;

async function staging(){
  const fixture=JSON.parse(await readFile(new URL('../packages/portal/fixtures/staging-native.json',import.meta.url),'utf8'));
  const old=structuredClone(fixture.legacy),image=Buffer.from(fixture.native.image.data,'base64'),binary=Buffer.from(fixture.binaries[0].base64,'base64');
  const images=join(root,'approved-images'),files=join(root,'approved-files'),outside=join(root,'NEVER-PROBE-external');
  for(const path of [images,files,outside])await mkdir(path);
  const cached=join(images,createHash('sha1').update(image).digest('hex')+'.png'),ordinary=join(files,'same.bin'),missing=join(images,'missing-approved.png');
  const index=join(sourceDir,'staging.json'),unselected=join(outside,'never-read-external.bin'),config=join(images,'config.ini');
  const network='https://example.invalid/no-fetch';await writeFile(cached,image);await writeFile(ordinary,binary);
  await writeFile(unselected,'Inert external filesystem audit marker.');await writeFile(config,'Inert excluded config audit marker.');
  await writeFile(join(images,'UNREFERENCED-never-open'),'Not selected by the legacy index.');
  for(const r of old.items)r.uri=r.uri.replace('$IMAGE',cached).replace('$FILE',ordinary).replace('$MISSING',missing);
  const ref=(id,uri)=>({...old.items[2],id,name:id,uri});
  old.items.push({...old.items[1],id:'inline-url',name:'URL',text:network},ref('external-ref',unselected),ref('external-unknown',join(outside,'unknown.bin')),
    ref('remote-file-uri',network),ref('restricted',config),ref('link',join(images,'link.bin')));
  old.items.push({...old.items[2],id:'bad-type',type:{toString:null}});
  await symlink(unselected,join(images,'link.bin'),'file');
  await writeFile(index,JSON.stringify(old,null,2));for(const p of [index,cached,ordinary,config,unselected])await chmod(p,0o400);
  const picked=[index,cached,ordinary];const original=await Promise.all(picked.map(file));
  let before,other;
  await mounted('gxde-plugin-portal',async ctx=>{
    const p=ctx.get('gxdePortal');before=(await p.stage(stageScope(p.hostId),{kind:'text',text:'keep existing staged note'},0)).snapshot;
    other=(await p.stage({...stageScope(p.hostId),sessionId:'other-session'},{kind:'text',text:'other session only'},0)).snapshot;
    const blocked=await cmd('busy',['staging','import',index,...stageFlags],1);assert.match(blocked.error,/writer|busy|open|unavailable/i);
  });
  const base=['staging','import',index,...stageFlags], gr=['--resource-dir',images], both=[...gr,'--resource-dir',files];
  const none=await cmd('no-grants',base,3,true);assert.equal(none.data.imported,2);assert.equal(none.data.status,'partial');
  assert.deepEqual(none.data.importedItems.map(i=>i.legacyId),['see-text','inline-url']);
  const justCache=await cmd('one-grant',[...base,...gr],3,true);assert.equal(justCache.data.imported,1);assert.deepEqual(justCache.data.importedItems.map(i=>i.legacyId),['see-image']);
  const allowed=await cmd('two-grants',[...base,...both],3,true);assert.equal(allowed.data.imported,1);assert.equal(allowed.data.importedItems[0].legacyId,'see-file');
  const skip=Object.fromEntries(allowed.data.skipped.map(i=>[i.id,i.reason]));
  assert.deepEqual(skip,{'see-missing':'missing-file','external-ref':'resource-not-authorized','external-unknown':'resource-not-authorized','remote-file-uri':'remote-uri',restricted:'restricted-source',link:'symlink-source','bad-type':'invalid-item'});
  const cold=await cmd('cold-list',['staging','list',...stageFlags]);assert.notEqual(cold.pid,allowed.pid);
  assert.equal(cold.data.items[0].id,before.items[0].id);
  const rows=cold.data.items.slice(1);assert.deepEqual(rows.map(i=>i.legacy.id),['see-image','see-text','see-file','inline-url']);
  for(const item of rows){const source=old.items.find(r=>r.id===item.legacy.id);assert.deepEqual([item.name,item.checked,item.pinned,item.createdAt],[source.name,source.checked,source.pinned,source.createdAt]);}
  assert.deepEqual(rows.map(i=>i.kind),['image','text','file','text']);assert.equal(rows[1].text,old.items[1].text);assert.equal(rows[3].text,network);
  let imageSha,fileSha;
  await mounted('gxde-plugin-portal',async ctx=>{const p=ctx.get('gxdePortal'),sc=stageScope(p.hostId);const im=p.readBytes(sc,rows[0].id),b=p.readBytes(sc,rows[2].id);
    assert.deepEqual(im,image);assert.deepEqual(b,binary);imageSha=hash(im);fileSha=hash(b);
    assert.deepEqual(p.snapshot({...sc,sessionId:'other-session'}),other);assert.throws(()=>p.readBytes({...sc,sessionId:'other-session'},rows[0].id));
  });
  const repeat=await cmd('repeat',[...base,...both],3);assert.equal(repeat.data.imported,0);assert.equal(repeat.data.deduplicated,0);assert.ok(repeat.data.alreadyImported);
  const again=await cmd('after-repeat',['staging','list',...stageFlags]);assert.deepEqual(again.data,cold.data);
  assert.equal((await cmd('other',['staging','list','--global'])).data.items.length,0);
  const invalid=join(sourceDir,'invalid-staging.json');await writeFile(invalid,'{"version":2,"items":[]}');
  await cmd('bad-envelope',['staging','import',invalid,...stageFlags],1);
  assert.deepEqual((await cmd('after-error',['staging','list',...stageFlags])).data,cold.data);
  await cmd('ambiguous',['staging','list','--global','--workspace','x'],2);
  const clean=join(sourceDir,'clean-staging.json');await writeFile(clean,JSON.stringify({version:1,items:old.items.slice(0,3)}),{mode:0o400});
  const separate=['staging','import',clean,'--workspace','clean-target',...both];
  const complete=await cmd('complete',separate);assert.equal(complete.data.status,'complete');assert.equal(complete.data.imported,3);assert.deepEqual(complete.data.skipped,[]);
  const retained=await cmd('retained',separate);assert.equal(retained.data.status,'retained');assert.equal(retained.data.imported,0);
  assert.deepEqual((await cmd('untouched-scope',['staging','list',...stageFlags])).data,cold.data);
  const after=await Promise.all(picked.map(file));assert.deepEqual(after,original);
  let syscallAudit=null;
  if(trace){
    const traces=[none.syscalls,justCache.syscalls,allowed.syscalls];
    const lines=traces.flatMap(t=>t.split('\n'));
    const forbidden=lines.filter(l=>l.includes('NEVER-PROBE-external')||l.includes('never-read-external.bin')||l.includes('UNREFERENCED-never-open')||l.includes('/config.ini"'));
    assert.deepEqual(forbidden,[]);assert.ok(!none.syscalls.includes(cached.split('/').at(-1)));
    assert.ok(justCache.syscalls.includes(cached.split('/').at(-1)));assert.ok(allowed.syscalls.includes('same.bin'));
    const inet=lines.filter(l=>/\b(?:connect|sendto|sendmsg)\(/.test(l)&&/AF_INET6?/.test(l));assert.deepEqual(inet,[]);
    syscallAudit={tracedImports:traces.length,forbiddenProbes:forbidden.length,outboundInternetCalls:inet.length,approvedCacheObserved:true,approvedFileObserved:true};
  }
  return {kind:'staging',scope:cold.data.scope,firstNoGrant:{exit:none.exit,added:none.data.imported},addedWithCache:justCache.data.imported,addedWithFile:allowed.data.imported,
    completeSource:{exit:complete.exit,added:complete.data.imported,repeatAdded:retained.data.imported},sourceSha256:original[0].sha256,
    actualRepeat:{exit:repeat.exit,added:repeat.data.imported,deduplicated:repeat.data.deduplicated},skipped:skip,
    coldRows:rows.map(i=>({id:i.legacy.id,kind:i.kind,pinned:i.pinned,checked:i.checked})),cachedImage:{bytes:image.length,sha256:imageSha},
    authorizedFile:{bytes:binary.length,sha256:fileSha},sourceFingerprintsUnchanged:isDeepStrictEqual(original,after),importPid:allowed.pid,readPid:cold.pid,syscallAudit};
}

async function todo(){
  const fixture=new URL('../packages/todo/fixtures/todo.json',import.meta.url),src=join(sourceDir,'todo.json');
  await copyFile(fixture,src);await chmod(src,0o400);const original=await file(src),legacy=JSON.parse(await readFile(src,'utf8'));
  const projection=JSON.parse(await readFile(new URL('../packages/todo/fixtures/native-projections.json',import.meta.url),'utf8')).initial;
  let existing,other,agent,linkRef,hostId;
  await mounted('gxde-plugin-todo',async ctx=>{
    const s=ctx.get('gxdeTodo');hostId=s.hostId;const scope=userScope(hostId);
    existing=await s.addUser(scope,'Pre-existing user item');other=await s.addUser({...scope,workspaceId:null},'Other/global item');
    agent=await s.importAgentProjection({...scope,sessionId:'agent-session'},projection);
    linkRef=await s.link(existing,s.taskReference(agent,0));
    const blocked=await cmd('busy',['todo','import',src,...targetFlags],1);assert.match(blocked.error,/busy|open|unavailable/i);assert.deepEqual(s.listUsers(scope),[existing]);
  });
  const list=async()=> (await cmd('todo-list',['todo','list',...targetFlags])).data.items;
  const conflictPath=join(sourceDir,'conflict.json');await writeFile(conflictPath,JSON.stringify({version:1,items:[...legacy.items,{id:existing.id,text:'Conflicting legacy entry',done:true,createdAt:1}]}));
  const conflict=await cmd('conflict',['todo','import',conflictPath,...targetFlags],1);assert.match(conflict.error,/conflict/i);assert.deepEqual(await list(),[existing]);
  const invalid=join(sourceDir,'invalid-todo.json');await writeFile(invalid,'{"version":1,"items":[{"id":"bad"}]}');
  await cmd('invalid',['todo','import',invalid,...targetFlags],1);assert.deepEqual(await list(),[existing]);
  await cmd('no-scope',['todo','import',src],2);await cmd('agent-scope',['todo','import',src,...targetFlags,'--session','agent-session'],2);
  const added=await cmd('import',['todo','import',src,...targetFlags],0,true),cold=await cmd('cold',['todo','list',...targetFlags]);assert.notEqual(added.pid,cold.pid);
  assert.equal(added.data.imported,legacy.items.length);assert.deepEqual(added.data.skipped,[]);assert.equal(cold.data.namespace,'user');
  const rows=cold.data.items;assert.deepEqual(rows.map(r=>r.id),[...legacy.items.map(i=>i.id),existing.id]);assert.deepEqual(rows.at(-1),existing);
  const simple=rows.slice(0,legacy.items.length).map(({id,text,done,createdAt})=>({id,text,done,createdAt}));assert.deepEqual(simple,legacy.items);
  assert.equal(rows[0].text,rows[2].text);assert.notEqual(rows[0].id,rows[2].id);assert.ok(rows.every(r=>r.namespace==='user'&&r.sessionId===null));
  let edited;
  await mounted('gxde-plugin-todo',async ctx=>{
    const s=ctx.get('gxdeTodo');assert.deepEqual(s.getAgentSnapshot(agent),agent);assert.deepEqual(s.linksFor(existing),[linkRef]);
    assert.ok(!ctx.get('tools')&&!ctx.get('sessions')&&!ctx.get('sessionController'));
    edited=await s.updateUser(rows[0],{text:'User edit after migration',done:true},rows[0].revision);await s.removeUser(rows[1],rows[1].revision);
  });
  const statePath=join(process.env.DSH_HOME,'gxde','todo','state.json'),saved=await file(statePath);
  const repeated=await cmd('repeat',['todo','import',src,...targetFlags]);assert.equal(repeated.data.imported,0);assert.equal(repeated.data.status,'retained');
  assert.deepEqual(repeated.data.skipped,legacy.items.map(({id})=>({id,reason:'identity-already-imported'})));assert.deepEqual(await file(statePath),saved);
  const afterRead=await list();assert.deepEqual(afterRead,[edited,rows[2],existing]);assert.deepEqual((await cmd('other-scope',['todo','list','--global'])).data.items,[other]);
  await mounted('gxde-plugin-todo',async ctx=>{const s=ctx.get('gxdeTodo');assert.deepEqual(s.getAgentSnapshot(agent),agent);assert.deepEqual(s.linksFor(existing),[linkRef]);});
  assert.deepEqual(await file(src),original);assert.equal(existsSync(join(process.env.DSH_HOME,'gxde','portal')),false);
  return {kind:'todo',scope:cold.data.scope,initial:{exit:added.exit,added:added.data.imported},coldRows:simple,
    repeat:{exit:repeated.exit,added:repeated.data.imported,identitiesKept:repeated.data.skipped.length},
    editedItemPreserved:isDeepStrictEqual(afterRead[0],edited),deletedItemResurrected:afterRead.some(i=>i.id===rows[1].id),
    agentSnapshotAndLinkUnchanged:true,existingIdConflict:conflict.exit,unchangedStateAfterRepeat:isDeepStrictEqual(saved,await file(statePath)),
    sourceSha256:original.sha256,sourceUnchanged:isDeepStrictEqual(original,await file(src)),importPid:added.pid,readPid:cold.pid};
}
const summary=await (kind==='todo'?todo():staging());
const activity=(await readFile(audit,'utf8')).trim().split('\n').map(s=>JSON.parse(s));
summary.cliActivity=Object.fromEntries(['sockets','http','fetch','children'].map(key=>[key,activity.reduce((s,v)=>s+v[key],0)]));
summary.cliProcesses=new Set(activity.map(a=>a.pid)).size;assert.ok(summary.cliProcesses>=2);
assert.deepEqual(summary.cliActivity,{sockets:0,http:0,fetch:0,children:0});
assert.equal(existsSync(join(process.env.DSH_HOME,'sessions')),false);
console.log(JSON.stringify(summary));
