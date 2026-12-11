import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { access, chmod, constants, lstat, mkdir, mkdtemp, open, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { basename, join, relative } from 'node:path';
import { contextHome } from '../../../test/context-host.mjs';
import { openFileTurns } from '../../../test/file-tool-turns.mjs';

let stage='process-authority';
async function prove() {
  assert.equal(process.platform,'linux');
  const status=await readFile('/proc/self/status','utf8');
  const field=name=>{const m=new RegExp('^'+name+':\\s*(\\S+)','m').exec(status);assert.ok(m);return m[1];};
  const caps={uid:process.getuid(),effective:field('CapEff'),permitted:field('CapPrm'),noNewPrivs:field('NoNewPrivs')};
  for(const v of [caps.effective,caps.permitted])assert.equal(BigInt('0x'+v)&6n,0n,'Do not use DAC_OVERRIDE or DAC_READ_SEARCH for this check');
  assert.equal(caps.noNewPrivs,'1');
  const [mode,...extra]=process.argv.slice(2);assert.ok(['new','reopen'].includes(mode)&&extra.length===0);
  stage='home'; const root=await contextHome(mode); const workspace=root.workspace;
  const identity=await stat(workspace,{bigint:true}); assert.ok(identity.isDirectory());
  const dir=await mkdtemp(join(workspace,'f096-notes-'));const sub=basename(dir);
  const adjacent=await mkdtemp(join(root.home,'f096-adjacent-'));const protectedDir=join(dir,'closed-folder');
  const path=join(dir,'page.txt'),secret=join(dir,'closed.txt'),nested=join(dir,'shelf');
  const visible=['Index of sample pages.','Second line: 青色。','Third line: crème.','End of this page.'];
  const sealedLabel='SEALED_F096_'+randomUUID(), hiddenName='private-'+randomUUID()+'.txt';
  const outsidePath = join(adjacent, hiddenName), outsideText = 'F096_OUTSIDE_' + randomUUID();
  const files=[{path,text:visible.join('\n')+'\n'},{path:join(nested,'cover.txt'),text:'The shelf is green.\n'},
    {path:secret,text:sealedLabel+'\n'},{path:join(protectedDir,hiddenName),text:'Locked shelf.\n'},
    {path:outsidePath,text:outsideText+'\n'}];
  let host;
  try{
    stage='fixtures';await Promise.all([nested,protectedDir].map(p=>mkdir(p,{mode:0o700})));
    await Promise.all(files.map(f=>writeFile(f.path,f.text,{flag:'wx',mode:0o600})));
    await chmod(secret,0);await chmod(protectedDir,0);
    for(const p of [secret,protectedDir])assert.equal((await lstat(p)).mode & 0o777,0);
    async function deniedByKernel(work){try{await work();}catch(error){assert.equal(error.code,'EACCES');return error.code;}throw Error('Owned mode-000 target was accessible');}
    const kernel={file:await deniedByKernel(async()=>{const fd=await open(secret,'r');await fd.close();}),
      directory:await deniedByKernel(()=>readdir(protectedDir))};
    await access(adjacent, constants.R_OK | constants.X_OK);
    await access(outsidePath, constants.R_OK);
    stage='host';host=await openFileTurns(root);const {ctx,rpcFrame,turn}=host;
    const session=await host.create('F096 file reads '+basename(dir)), scope={workspaceFileScopeId:session.id};
    assert.equal(ctx.sessions.get(session.id).header.cwd,workspace);
    const policy=async()=>(await host.rpc('session/projections',{request:{sessionId:session.id}})).values.permissions.currentValue;
    const before=await policy();assert.equal(before,'workspace-write');
    const ask=async(method,args)=>({method,args,frame:await rpcFrame(method,args)});
    const read=(path,range={})=>ask('workspaceFiles/read',{...scope,path,range});
    const list=path=>ask('workspaceFiles/list',{...scope,path});
    const inFile=relative(workspace,path), closedFile=relative(workspace,secret), window={offset:2,limit:2};
    const cases={}; stage='allowed';
    cases.panelRead=await read(inFile,window); const page=cases.panelRead.frame.result;assert.equal(page.ok,true);
    assert.deepEqual({offset:page.value.offset,lines:page.value.lines,text:page.value.text,eof:page.value.eof},
      {offset:2,lines:2,text:visible[1]+'\n'+visible[2],eof:false});
    assert.equal(page.value.absolutePath,path);assert.equal(page.value.bytes,Buffer.byteLength(files[0].text));
    cases.agentRead=await turn(session,'bounded page','read',{file_path:inFile,...window});
    const ok=cases.agentRead;assert.equal(ok.execution.isError,false);assert.equal(ok.execution.value.totalLines,4);
    assert.deepEqual(ok.execution.value.lines,[{number:2,text:visible[1]},{number:3,text:visible[2]}]);
    assert.equal(ok.execution.value.path,path);assert.equal(ok.observations[0].version,page.value.version);
    assert.ok(ok.modelMessage.content[0].text.includes('2: '+visible[1]+'\n3: '+visible[2]));
    for(const text of [visible[0],visible[3]])assert.ok(!ok.modelMessage.content[0].text.includes(text));
    cases.panelList=await list(sub);const listing=cases.panelList.frame.result;assert.equal(listing.ok,true);assert.equal(listing.value.truncated,false);
    assert.equal(listing.value.path,sub);
    assert.deepEqual(Object.fromEntries(listing.value.entries.map(e=>[e.name,e.type])),{'closed-folder':'directory','closed.txt':'file','page.txt':'file',shelf:'directory'});
    cases.panelNestedList=await list(relative(workspace,nested));const inner=cases.panelNestedList.frame.result;assert.equal(inner.ok,true);
    assert.deepEqual(inner.value.entries,[{name:'cover.txt',type:'file',size:Buffer.byteLength(files[1].text)}]);
    stage='refusals';cases.panelClosedFile=await read(closedFile,window);cases.panelClosedDirectory=await list(relative(workspace,protectedDir));
    cases.panelOutsideFile = await read(outsidePath);
    cases.panelOutsideBytes = await ask('workspaceFiles/readBytes', { ...scope, path: outsidePath, options: {} });
    cases.panelOutsideStat = await ask('workspaceFiles/stat', { ...scope, path: outsidePath });
    cases.panelOutsideDirectory=await list(adjacent);
    cases.panelMissing=await read(join(sub,'no-such-page.txt'));
    function refused(r){const v=r.frame.result;assert.equal(v.ok,false);assert.ok(!Object.hasOwn(v,'value') && v.error?.code);
      const rendered = JSON.stringify(v);
      for (const sentinel of [sealedLabel, outsideText]) assert.ok(!rendered.includes(sentinel));
      return v.error;
    }
    assert.match(refused(cases.panelClosedFile).message,/permission denied|EACCES/i);
    assert.match(refused(cases.panelClosedDirectory).message,/permission denied|EACCES/i);
    for (const key of ['panelOutsideFile', 'panelOutsideBytes', 'panelOutsideStat', 'panelOutsideDirectory']) {
      assert.equal(refused(cases[key]).code, 'workspace-file/outside-workspace');
    }
    assert.ok(!JSON.stringify(cases.panelOutsideDirectory.frame.result).includes(hiddenName));
    assert.equal(refused(cases.panelMissing).code,'workspace-file/not-found');
    cases.agentClosedFile=await turn(session,'permission denied','read',{file_path:closedFile});
    const bad=cases.agentClosedFile;assert.equal(bad.execution.isError,true);assert.ok(bad.result.data.message.isError && bad.modelMessage.isError);
    assert.equal(Object.hasOwn(bad.execution,'value'),false);assert.equal(bad.observations.length,0);
    assert.match(bad.modelMessage.content[0].text,/permission denied|EACCES/i);assert.ok(!JSON.stringify(bad).includes(sealedLabel));
    cases.agentOutsideFile = await turn(session, 'outside workspace', 'read', { file_path: outsidePath });
    const outside = cases.agentOutsideFile;
    assert.equal(outside.execution.isError, true);
    assert.match(outside.modelMessage.content[0].text, /outside the session workspace/i);
    assert.ok(!Object.hasOwn(outside.execution, 'value') && !JSON.stringify(outside).includes(outsideText));
    assert.deepEqual(outside.observations, []);

    stage = 'second-authorized-workspace';
    const { workspace: secondWorkspace } = await host.rpc('workspace/create', { request: { path: adjacent } });
    const { sessionId: secondSessionId } = await host.rpc('session/create', {
      request: { workspaceId: secondWorkspace.workspaceId, agentPreset: 'standard' },
    });
    assert.equal(ctx.sessions.get(secondSessionId).header.cwd, adjacent);
    const secondScope = { workspaceFileScopeId: secondSessionId };
    cases.secondWorkspaceRead = await ask('workspaceFiles/read', { ...secondScope, path: hiddenName, range: {} });
    assert.equal(cases.secondWorkspaceRead.frame.result.value.text, outsideText);
    cases.secondWorkspaceList = await ask('workspaceFiles/list', { ...secondScope, path: '.' });
    assert.deepEqual(cases.secondWorkspaceList.frame.result.value.entries, [
      { name: hiddenName, type: 'file', size: Buffer.byteLength(outsideText + '\n') },
    ]);
    stage='postconditions';const after=await policy();assert.equal(after,before);assert.equal(host.network.blocked,0);
    for(const p of [secret,protectedDir])assert.equal((await lstat(p)).mode&0o777,0);
    const events=await host.events(session.id);assert.ok(!events.some(e=>e.type==='approval/asked'||e.type==='approval/decided'));
    assert.deepEqual(events.filter(e=>e.type==='tool/call').map(e=>e.data.name),['read','read','read']);
    return {dsh:'0.2.2-rc.1',preset:'standard',node:process.version,scope:{workspace,workspaceId:host.workspaceId,hostId:ctx.gxdeWorkspace.hostId,
      workspaceIdentity:{dev:String(identity.dev),ino:String(identity.ino)},sessionId:session.id,fixtureDirectory:sub},caps,kernel,
      permissions:{before,after},cases,unapprovedBytesReturned:false,blockedNetworkOperations:host.network.blocked,
      boundary:'DSH session workspace for read and list; Linux DAC independently enforced inside the workspace.'};
  }finally{
    try{await host?.close();}finally{
      // Authorization is not relaxed for any read: the Host is gone before its test-owned folder is made removable.
      await chmod(protectedDir,0o700).catch(e=>{if(e.code!=='ENOENT')throw e;});
      await rm(dir,{recursive:true,force:true});await rm(adjacent,{recursive:true,force:true});
    }
  }
}
try{console.log('GXDE_FILE_READ_SCOPE '+JSON.stringify(await prove()));}
catch(e){const where=/file-(?:read-scope-host|tool-turns)[.]mjs:(\d+):\d+/.exec(e?.stack??'');
  process.stderr.write('GXDE_FILE_READ_FAILED '+stage+'_'+(where?.[1]??'native')+'\n');process.exitCode=1;}
