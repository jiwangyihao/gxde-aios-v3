// Exercise only the two operator-owned Markdown files and the installed standard Web preset.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, rename, writeFile } from 'node:fs/promises';
import { dirname, join, relative, sep } from 'node:path';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const name = 'palette-notes';
const notes = {
  user: {description:'Personal notebook description.',body:'The notebook cover is amber.'},
  project: {description:'Project notebook description.',body:'The notebook cover is indigo.'},
};
function markdown(note, flags = []) {
  return ['---','name: ' + name,'description: ' + note.description,...flags,'---','',note.body,''].join('\n');
}
let stage='private-home';
async function main() {
  const root=await contextHome();
  const project=join(root.workspace,'project'), nested=join(project,'nested'), other=join(root.workspace,'sibling');
  const userFile=join(process.env.DSH_HOME,'skills',name,'SKILL.md'), projectFile=join(project,'.dsh','skills',name,'SKILL.md');
  // Local operator installation is a Markdown bundle in a discovered root. Neither directory contains an executable or resource.
  await Promise.all([dirname(userFile),dirname(projectFile),nested,join(project,'.git'),other].map(p=>mkdir(p,{recursive:true,mode:0o700})));
  await writeFile(userFile,markdown(notes.user),{flag:'wx',mode:0o600});
  const label=path=>relative(root.home,path).split(sep).join('/');
  stage='boot';
  const host=await startContextHost({...root,patches:[{id:'llm-pi-ai',disabled:true}]});
  const {ctx,rpc}=host;
  let modelRequests=0, changed=0, conflictWarning;
  ctx.on('llm/stream',(_req,next)=>{ modelRequests++; return next(); },{prepend:true});
  ctx.logger.exporter({colors:false,export(row) {
    const text=row.args[0];
    if(row.type==='warn' && typeof text==='string' && text.startsWith('skill "'+name+'" from ') && text.includes('higher-priority skill')) conflictWarning=text;
  }});
  try {
    async function session(path) {
      const {workspace}=await rpc('workspace/create',{request:{path}});
      const {sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId}});
      const {agent}=await ctx.sessionController.resolveAgent(sessionId);
      assert.equal(ctx.workingDirectory.get(agent.session),path); return agent;
    }
    async function permissions(agent) {
      const view=await rpc('session/projections',{request:{sessionId:agent.id}});
      assert.equal(view.kind,'sequenced'); return view.values.permissions.currentValue;
    }
    const a=await session(nested), b=await session(other);
    assert.notEqual(a.id,b.id);
    const preset=ctx.agentPresets.presetForSession(a.session) ?? ctx.agentPresets.defaultId;
    const before=await permissions(a);
    // Every lookup uses session identity or skill name only, never an expected winning path, rank or marker.
    async function inspect(agent) {
      const menu=(await rpc('skills/list',{request:{sessionId:agent.id}})).skills.filter(row=>row.name===name);
      const registry=ctx.agentPresets.serviceFor(agent,'skills') ?? ctx.skills;
      const cwd=await ctx.workingDirectory.ensure(agent,AbortSignal.timeout(4000));
      const snapshot=await registry.snapshot({scope:agent,cwd,signal:AbortSignal.timeout(4000)});
      assert.equal(snapshot.complete,true); const matches=snapshot.skills.filter(row=>row.name===name);
      assert.equal(matches.length,1); assert.ok(menu.length<=1);
      const [win]=matches;
      const id=randomUUID();
      const batch=await agent.ctx.tools.execute({agent,signal:AbortSignal.timeout(4000),calls:[{type:'tool-call',id,name:'skill',arguments:JSON.stringify({name})}]});
      assert.equal(batch.results.length,1); assert.equal(batch.results[0].callId,id);
      const res=batch.results[0].result;
      let tool;
      if(res.isError) {
        assert.ok(!Object.hasOwn(res,'value'));
        assert.ok(res.content.some(block=>block.type==='text' && block.text.includes(res.error.message)));
        tool={refused:res.error.message};
      } else {
        const v=res.value; assert.equal(v.name,name); assert.equal(v.resourceBase.kind,'directory');
        // Inspect the actual tool-consumer output as well as its canonical value. Do not invoke the loaded text.
        const bodies=res.content.filter(block=>block.type==='text').flatMap(block=>[...block.text.matchAll(/<skill_instructions>\n([^<]*)\n<\/skill_instructions>/g)].map(m=>m[1]));
        assert.deepEqual(bodies,[v.content]); tool={body:v.content,base:label(v.resourceBase.path),provider:v.provider};
      }
      return {sessionId:agent.id,cwd:label(cwd),winner:{source:win.source,provider:win.provider,path:label(win.path),...win.invocation},
        menu:menu.map(row=>({description:row.description,path:label(row.path),modelInvocable:row.modelInvocable})),tool};
    }
    async function change(action) {
      const signal=AbortSignal.timeout(4500), notice=Promise.withResolvers();
      const fail=()=>notice.reject(new Error('No native skill invalidation'));
      signal.addEventListener('abort',fail,{once:true});
      const off=ctx.on('skills/change',()=>notice.resolve());
      try { await Promise.all([notice.promise,action()]); changed++; }
      finally { off(); signal.removeEventListener('abort',fail); }
    }
    const install=(flags,first=false)=>change(()=>writeFile(projectFile,markdown(notes.project,flags),{flag:first?'wx':'w',mode:0o600}));
    const observations={};
    stage='user-only'; observations.userOnly=await inspect(a);
    stage='collision'; await install([],true); observations.collision=await inspect(a);
    assert.ok(conflictWarning,'No native conflict diagnostic');
    stage='sibling'; observations.sibling=await inspect(b);
    stage='no-model'; await install(['disable-model-invocation: true']); observations.noModel=await inspect(a);
    stage='no-user'; await install(['user-invocable: false']); observations.noUser=await inspect(a);
    stage='neither'; await install(['disable-model-invocation: true','user-invocable: false']); observations.neither=await inspect(a);
    stage='withdrawn'; await change(()=>rename(projectFile,join(root.home,'withdrawn.md'))); observations.withdrawn=await inspect(a);
    const after=await permissions(a), {sandbox,approval}=ctx.permissionPresets.resolve(after);
    return {runtime:process.version,preset,name,files:{user:label(userFile),project:label(projectFile)},observations,
      conflictWarning,observedEdits:changed,permissions:{before,after,sandbox,approval},modelRequests,deniedOperations:host.network.blocked};
  } finally { await host.close(); }
}
try { console.log('GXDE_SKILL_CONFLICT '+JSON.stringify(await main())); }
catch(error) {
  const line=/skill-conflict-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+stage+'_'+(line ?? 'native')+'\n'); process.exitCode=1;
}
