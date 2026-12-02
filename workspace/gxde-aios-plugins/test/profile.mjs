// Stock host installation test. Isolated HOME is supplied by profile.test.ts, never inherited.
import assert from 'node:assert/strict';
import { mkdir,writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { loadLayeredEnv } from '@deepseek-ai/dsh-app-boot';
import { runProfile } from '@deepseek-ai/dsh/profile-boot';
import { localProfile } from '../scripts/local-profile.mjs';
import { modelFixture } from './concurrent-turns.mjs';
const model=await modelFixture();
const overlay=resolve('gxde.patch.json'); await writeFile(overlay,JSON.stringify([...localProfile(),...model.patches]));
const {ctx,shutdown}=await runProfile({profile:'web',environment:loadLayeredEnv('gxde-integration'),patchFiles:[overlay],args:['--no-open','--host','127.0.0.1','--port','0']});
try {
  const get=name=>{ const result=ctx.get(name); assert.ok(result,name+' not loaded');return result; };
  const workspace=get('gxdeWorkspace'),portal=get('gxdePortal'),todo=get('gxdeTodo'),accounts=get('gxdeAccountCost');
  const directory=resolve('sample'); await mkdir(directory);
  const {ref}=await workspace.openDirectory(directory); const session=await workspace.createSession(ref);
  assert.equal(portal.hostId,ref.hostId); assert.equal(todo.hostId,ref.hostId); assert.equal(accounts.hostId,ref.hostId);
  const userScope={...ref,sessionId:null}; const task=await todo.addUser(userScope,'Check attachments');
  const staged=await portal.stage(session,{kind:'text',text:'private draft'},0);
  assert.equal(todo.getUser(task).text,'Check attachments'); assert.equal(portal.snapshot(session).items[0].id,staged.item.id);
  assert.equal(portal.snapshot({...session,sessionId:null}).items.length,0);
  assert.deepEqual(accounts.listAccounts(),[]);assert.equal(accounts.summaryForSession(session.sessionId),undefined);
  assert.equal(await get('gxdeSearchPolicy').ready(),false,'isolated host has no configured provider credentials');
  const remote=await get('gxdeRemoteCompanion').refreshRemote();assert.equal(remote.online,false);assert.equal(remote.pairing,null);
  const safety=get('gxdeDesktopControl').snapshot();assert.equal(safety.safety.state,'unavailable');assert.equal(safety.pairingIsPermission,false);
  const mascots=get('gxdeMascotPack');assert.equal(mascots.current.status,'none');assert.deepEqual(await mascots.list(),[]);
  // A loader row existing is not enough: read live non-sensitive views from the real DSH bridge.
  const origin=get('webApp').getAdvertisedUrl();const login=await fetch(get('connection').authenticatedUrl(origin),{redirect:'manual'});
  const cookie=login.headers.getSetCookie().find(s=>s.startsWith('dsh-auth-'))?.split(';')[0];assert.ok(cookie);
  const headers={cookie},caps='v=1&app=0.10.0&surfaces=panels,turn.note&locale=en-US';
  const response=await fetch(new URL('/dsh-go/v1/contributions?'+caps,origin),{headers});assert.equal(response.status,200);
  const {plugins}=await response.json();
  for (const [pkg,id] of [['gxde-plugin-workspace','group'],['gxde-plugin-account-cost','account-cost'],['gxde-plugin-desktop-control','safety']]) {
    const row=plugins.find(p=>p.pkg===pkg);assert.equal(row?.state,'ok',JSON.stringify(row));assert.equal(row.contributes.panels.find(p=>p.id===id)?.ready,true);
    const r=await fetch(new URL('/dsh-go/v1/views/'+pkg+'/'+id+'?'+caps+'&sessionId='+session.sessionId,origin),{headers});
    assert.equal(r.status,200);const body=await r.json();assert.ok(body.view?.type,'missing '+id+' view');
    if(id==='safety')assert.equal(body.data.safety.state,'unavailable');
  }
  await model.exercise(ctx,session);
  const panel=await fetch(new URL('/dsh-go/v1/views/gxde-plugin-account-cost/account-cost?'+caps+'&sessionId='+session.sessionId,origin),{headers});
  assert.equal(panel.status,200);const {view}=await panel.json();assert.equal(view.type,'stack');
  const metrics=new Map(view.children.filter(node=>node.type==='metric').map(node=>[node.label,node]));
  assert.equal(metrics.get('Uncached input tokens').value,'11');
  assert.equal(metrics.get('Cache read tokens').value,'Unknown');
  assert.equal(metrics.get('Effective cost (one source per request)').value,'Unknown');
  console.log('GXDE_PROFILE_VERIFIED');
}finally{await model.close();await shutdown.shutdown(0);}
