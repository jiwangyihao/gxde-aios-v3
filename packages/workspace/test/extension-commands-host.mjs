// F107: package files are our own; the real profile manager, Loader and command registry make every selection.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join, sep } from 'node:path';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const amber='gxde-f107-amber', indigo='gxde-f107-indigo', names=[amber,indigo], command='edition-note';
const runtime='0.2.2-rc.1';
const words={
  [amber]:{description:'Show the amber edition note.',hint:'Amber edition; no argument needed.',text:'The amber edition is a pocket notebook.'},
  [indigo]:{description:'Show the indigo edition note.',hint:'Indigo edition; no argument needed.',text:'The indigo edition is a desk notebook.'},
};
let stage='prepare';
async function localPackage(home,name,future=false) {
  const dir=join(home,'editions',name+(future?'-future':'')); await mkdir(dir,{recursive:true,mode:0o700});
  const version=future?'2.0.0':'1.0.0', copy=words[name];
  const descriptor={definitionId:name+'/'+command,name:command,description:copy.description,input:{hint:copy.hint}};
  const result={kind:'success',text:copy.text};
  // This is the complete extension body. No imports, install scripts, tools, prompts, browser code or file access.
  const module='export const name='+JSON.stringify(name)+';\nexport const inject=["commands"];\nexport function apply(ctx){ctx.commands.register({...'
    +JSON.stringify(descriptor)+',handler:()=>('+JSON.stringify(result)+')});}\n';
  const manifest={name,version,private:true,type:'module',description:copy.description,main:'./entry.mjs',
    exports:{'.':'./entry.mjs','./package.json':'./package.json','./cordis.patch.yml':'./cordis.patch.yml'},
    engines:{dsh:future?'>=99.0.0':runtime},dsh:{bundle:{patch:'./cordis.patch.yml'}}};
  for(const [file,content] of [['package.json',JSON.stringify(manifest)],['entry.mjs',module],
    ['cordis.patch.yml',JSON.stringify([{insert:[{id:name+'-command',name}]}])]]) {
    await writeFile(join(dir,file),content,{flag:'wx',mode:0o600});
  }
  return dir;
}

async function main() {
  const [mode,...extra]=process.argv.slice(2); assert.ok(['commands','version-gate'].includes(mode) && !extra.length);
  const first=mode==='commands', root=await contextHome(first?'restartable':'reopen');
  const {prepareProfile}=await import('@deepseek-ai/dsh/profile-boot');
  const profile=prepareProfile('web'); assert.ok(profile.dir.startsWith(process.env.DSH_HOME+sep));
  const dirs=first?await Promise.all(names.map(n=>localPackage(root.home,n))):[await localPackage(root.home,indigo,true)];
  stage='offline-files';
  // Only materialize the local file: dependencies. This is not dsh plugin add or a registry installation.
  execFileSync('npm',['install','--offline','--ignore-scripts','--no-audit','--no-fund','--no-package-lock','--install-links=false',
    '--update-notifier=false','--cache',join(root.home,'npm-cache'),'--userconfig',join(root.home,'user.npmrc'),
    '--globalconfig',join(root.home,'global.npmrc'),...dirs.map(d=>'file:'+d)],{cwd:profile.dir,timeout:8000,stdio:['ignore','pipe','pipe']});
  stage='boot'; const host=await startContextHost({...root,patches:[{id:'llm-pi-ai',disabled:true}]});
  const {ctx,rpc}=host; let modelRequests=0;
  ctx.on('llm/stream',(_req,next)=>{modelRequests++;return next();},{prepend:true});
  const label=s=>s.replaceAll(root.home,'$HOME');
  try {
    const {workspace}=await rpc('workspace/create',{request:{path:root.workspace}});
    const {sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId}});
    const policy=async()=>(await rpc('session/projections',{request:{sessionId}})).values.permissions.currentValue;
    const before=await policy(), grantsBefore=await rpc('pluginManager/listVersionExemptions');
    assert.deepEqual(grantsBefore.exemptions,{});
    const list=async()=>await rpc('commands/list',{agentId:sessionId});
    const calls=[];
    async function execute(submittedAttachments=[]) {
      const receipt=await rpc('commands/execute',{agentId:sessionId,line:'/'+command,submittedAttachments});
      if(receipt==null) return null;
      assert.equal(typeof receipt.commandId,'string'); calls.push(receipt); return receipt;
    }
    async function facts() {
      const [bundles,live]=await Promise.all([rpc('pluginManager/listBundles'),rpc('pluginInventory/list')]);
      const selected=bundles.filter(b=>names.includes(b.name)); assert.equal(selected.length,2);
      return Object.fromEntries(selected.map(b=>{
        const rows=live.entries.filter(r=>r.moduleName===b.name).map(r=>({entryId:r.entryId,moduleName:r.moduleName,
          enabled:r.enabled,phase:r.fiberPhase,...r.diagnostic?{diagnostic:label(r.diagnostic)}:{},fields:Object.keys(r).sort()}));
        return [b.name,{version:b.version,source:label(b.source),installed:b.installed,enabled:b.enabled,availability:b.availability,
          official:b.official,description:b.description,fields:Object.keys(b).sort(),declarations:b.rows.map(r=>({rowId:r.rowId,moduleName:r.moduleName,entryId:r.entryId})),
          rows,...b.error?{error:b.error}:{}}];
      }));
    }
    async function toggle(name,enabled) {
      const res=await rpc('pluginManager/setBundleEnabled',{name,enabled});
      return {application:res.application,changed:res.changed,target:res.target,enabled:res.enabled,...res.error?{error:{...res.error,
        ...res.error.diagnostic?{diagnostic:label(res.error.diagnostic)}:{}}}:{},...res.restartReason?{restartReason:res.restartReason}:{}};
    }
    async function observe() {
      const catalog=await list(), descriptors=catalog.filter(d=>d.name===command);
      assert.ok(descriptors.length<=1); // on this same global layer there is one callable spelling or none
      return {packages:await facts(),menu:descriptors,helpCommandListed:catalog.some(d=>d.name==='help'),execution:await execute()};
    }
    const states={}, changes={}, deniedInputs={};
    stage='baseline'; states.baseline=await observe();
    if(first){
      stage='enable-amber'; changes.amberOn=await toggle(amber,true); states.amberOnly=await observe();
      // A syntactically valid receipt reference; no bytes are uploaded or fetched. The dispatcher must refuse attachments before resolving it.
      const reference=[{type:'file',receiptId:'unused-local-fixture-reference'}];
      deniedInputs.amber=await execute(reference);
      stage='collision'; changes.indigoOn=await toggle(indigo,true); states.collision=await observe();
      stage='release-name'; changes.amberOff=await toggle(amber,false); states.afterRelease=await observe();
      if(states.afterRelease.execution===null) {
        // Record what happened *before* any operator intervention, then explicitly retry the failed registration through the manager.
        changes.resetIndigo=await toggle(indigo,false); changes.retryIndigo=await toggle(indigo,true);
      }
      stage='indigo-alone'; states.indigoOnly=await observe(); deniedInputs.indigo=await execute(reference);
      stage='disable-all'; changes.indigoOff=await toggle(indigo,false); states.allOff=await observe();
    } else {
      // A separate deliberately incompatible edition of the same local package. Never change its declared range or grant an exemption.
      stage='version-refusal'; changes.incompatible=await toggle(indigo,true); states.refused=await observe();
    }
    stage='session-records';
    const page=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}}); assert.ok(!page.hasMore);
    const events=page.records.filter(r=>r.type==='event').map(r=>r.event);
    const runs=events.filter(e=>e.type==='command/run' && e.data.name===command), dones=events.filter(e=>e.type==='command/done');
    assert.equal(runs.length,calls.length); assert.equal(dones.length,calls.length);
    for(const {commandId,result} of calls){
      const run=runs.find(e=>e.data.commandId===commandId), done=dones.find(e=>e.data.commandId===commandId);
      assert.ok(run && done && run.seq<done.seq); assert.equal(run.data.source.kind,'user');
      assert.equal(done.data.kind,result.kind); assert.equal(done.data.text,result.text);
    }
    const grantsAfter=await rpc('pluginManager/listVersionExemptions'); assert.deepEqual(grantsAfter.exemptions,grantsBefore.exemptions);
    return {mode,node:process.version,dsh:runtime,profile:'web',hostId:ctx.gxdeWorkspace.hostId,sessionId,command,states,changes,deniedInputs,
      permissions:{before,after:await policy(),versionExemptions:grantsAfter.exemptions},pairedCommandEvents:runs.length,
      turnStarts:events.filter(e=>e.type==='turn/start').length,modelRequests,deniedOperations:host.network.blocked};
  } finally { await host.close(); }
}
try { console.log('GXDE_EXT_COMMAND '+JSON.stringify(await main())); }
catch(error){const line=/extension-commands-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+stage+'_'+(line??'native')+'\n');process.exitCode=1;}
