// Isolated native host, native attachment store and real local HTTP receiver. No process-wide user state.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { execFile } from 'node:child_process';
import { readFile,unlink,writeFile } from 'node:fs/promises';
import { join,resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { startPortalHost } from '../../../test/portal-host.mjs';
const mode=process.argv[2]; assert.ok(['cordis','http','provider-error'].includes(mode));
const inputDir=resolve(process.env.GXDE_CONTRACTS_DIR ?? fileURLToPath(new URL('../../../../contracts/',import.meta.url)),'attachments');
const [input,png,text]=await Promise.all(['input.json','source.png','text.txt'].map(name=>readFile(join(inputDir,name))));
const spec=JSON.parse(input),hash=bytes=>createHash('sha256').update(bytes).digest('hex');
assert.equal(hash(png),spec.image.sha256);assert.equal(hash(text),spec.text.sha256);
const root=resolve('fixture'); let seed;
const {ctx,ready,close}=await startPortalHost(root,{beforeBoot:async(dshHome)=>{
  // A replacement must keep stricter stock deployment settings, not reset them to defaults.
  await writeFile(join(dshHome,'cordis.patch.yml'),JSON.stringify([{id:'attachment-local',config:{maxImagesPerMessage:2,maxImageBytes:8192,normalizedImageMaxBytes:1024}}]));
  const sourcePath=join(dshHome,'source-window.png');
  const {stdout}=await promisify(execFile)(process.execPath,[fileURLToPath(new URL('./phase2-seed.mjs',import.meta.url)),sourcePath,inputDir]);
  seed=JSON.parse(stdout); await unlink(sourcePath); // The test-owned dragged file, never the shared W1 input.
}});
const lines=async name=>(await readFile(join(root,name),'utf8')).split('\n').filter(Boolean).map(s=>JSON.parse(s));
const counts=async()=>({wire:(await lines('wire.jsonl')).filter(r=>r.phase==='request').length,model:(await lines('receive.jsonl')).length});
let report;
try {
  const portal=ctx.get('gxdePortal'), sender=ctx.get('gxdePortalSend'), sessions=ctx.get('sessionController');
  const attachments=ctx.get('attachments');assert.equal(attachments.imageLimits.maxImagesPerMessage,2);assert.equal(attachments.imageLimits.maxImageBytes,8192);
  assert.equal(attachments.normalizationPolicy.maxBytes,1024);
  const target={hostId:ready.hostId,workspaceId:ready.workspaceId,sessionId:ready.targetSessionId};
  const other={...target,sessionId:ready.otherSessionId}, textOnly={...target,sessionId:ready.textOnlySessionId};
  const state=ref=>sessions.state({sessionId:ref.sessionId},AbortSignal.timeout(4000));
  const [targetBefore,otherBefore,textOnlyBefore]=await Promise.all([target,other,textOnly].map(state));
  const pick={expectedRevision:seed.revision,itemIds:[seed.textId,seed.imageId]};
  assert.equal(seed.scope.hostId,target.hostId);
  await assert.rejects(readFile(seed.sourcePath),{code:'ENOENT'});
  const originalIndex=portal.snapshot(seed.scope);
  assert.deepEqual(portal.readBytes(seed.scope,seed.imageId),png);
  const ignored=sender.prepare(seed.scope,other,pick); assert.equal(ignored.discard(),true); await assert.rejects(ignored.send(),{code:'closed'});
  assert.throws(()=>sender.prepare(seed.scope,{...target,hostId:'wrong-host'},pick));
  assert.throws(()=>sender.prepare(seed.scope,{...target,workspaceId:'wrong-workspace'},pick));
  const pickerTarget={...target};const draft=sender.prepare(seed.scope,pickerTarget,pick);pickerTarget.sessionId=other.sessionId;
  const beforeSend=await counts();assert.deepEqual(beforeSend,{wire:0,model:0});
  assert.equal((await state(target)).cursor,targetBefore.cursor);
  const signal=()=>AbortSignal.timeout(7000);
  const login=await fetch(ready.launchUrl,{redirect:'manual'});const cookie=login.headers.getSetCookie().find(s=>s.startsWith('dsh-auth-'))?.split(';')[0];assert.ok(cookie);
  const httpSend=async(ref,requestId)=>{
    const projected=portal.projectDraft(seed.scope,pick);assert.equal(projected.status,'ready');
    const rpcId=randomUUID();const res=await fetch(new URL('/api/session/prompt',ready.launchUrl),{method:'POST',headers:{cookie,'content-type':'application/json'},
      body:JSON.stringify({type:'client-request',rpcId,method:'session/prompt',payload:{args:{request:{sessionId:ref.sessionId,requestId,mode:'queue',content:projected.content}}}}),signal:signal()});
    assert.equal(res.status,200);const env=await res.json();assert.equal(env.rpcId,rpcId);return env.result;
  };
  if(mode!=='http') await assert.rejects(sender.prepare(seed.scope,textOnly,pick).send(signal()), e=>e.code==='session/attachment-invalid' && e.details?.reason==='MODEL_DOES_NOT_SUPPORT_IMAGES');
  else {const rejection=await httpSend(textOnly,randomUUID());assert.equal(rejection.ok,false);assert.equal(rejection.error.code,'session/attachment-invalid');assert.equal(rejection.error.details.reason,'MODEL_DOES_NOT_SUPPORT_IMAGES');}
  assert.equal((await state(textOnly)).cursor,textOnlyBefore.cursor);assert.deepEqual(portal.snapshot(seed.scope),originalIndex);
  const beforeTargetSend=await counts();assert.deepEqual(beforeTargetSend,{wire:mode==='http'?1:0,model:0});
  if(mode==='provider-error')await writeFile(join(root,'reject-next-target'),'',{flag:'wx',mode:0o600});
  if(mode!=='http') {
    const first=draft.send(signal());assert.equal(draft.send(),first);assert.deepEqual(await first,{status:'admitted',target,requestId:draft.requestId});
    assert.equal((await draft.send()).requestId,draft.requestId);
  } else {const accepted=await httpSend(target,draft.requestId);assert.deepEqual(accepted,{ok:true,value:{accepted:true}});}
  const settled=await sessions.wait({sessionId:target.sessionId,timeoutMs:6000},signal());assert.equal(settled.reason,'idle');
  const page=await sessions.events({address:{kind:'session',sessionId:target.sessionId},maxMessages:100},signal());
  const events=page.records.map(r=>r.event);
  const user=events.findIndex(e=>e.type==='user/message'&&e.data.source?.rpcId===draft.requestId);assert.ok(user>=0,'missing accepted user request');
  const opened=events.slice(0,user).findLast(e=>e.type==='turn/start');assert.ok(opened);
  const end=events.slice(user+1).find(e=>e.type==='turn/end'&&e.data.turn===opened.data.turn);assert.ok(end,'missing terminal event for the submitted turn');
  assert.equal(end.data.reason.kind,mode==='provider-error'?'error':'completed');
  assert.equal(JSON.stringify(settled.output.records).includes(ready.reply),mode!=='provider-error');
  const rows=await lines('receive.jsonl');assert.equal(rows.length,1);const [row]=rows;
  assert.equal(row.status,mode==='provider-error'?'provider-rejected':'accepted');assert.equal(row.sessionId,target.sessionId);assert.equal(row.model,ready.models.target.model);
  const textIndex=row.texts.indexOf(text.toString('utf8'));assert.notEqual(textIndex,-1,'full text with original spacing/newlines is required');
  assert.equal(row.images.length,1);const [image]=row.images;assert.equal(image.mediaType,spec.image.mediaType);
  assert.equal(image.byteLength,spec.image.bytes);assert.equal(image.sha256,spec.image.sha256);assert.deepEqual(await readFile(join(root,image.file)),png);
  const t=row.content.find(p=>p.type==='text' && p.textIndex===textIndex),i=row.content.find(p=>p.type==='image');
  assert.equal(t.messageIndex,i.messageIndex);assert.ok(t.partIndex<i.partIndex,'selection order changed at the model');
  assert.equal((await state(other)).cursor,otherBefore.cursor);assert.deepEqual(portal.snapshot(seed.scope),originalIndex);
  const successCounts=await counts();assert.deepEqual(successCounts,{wire:mode==='http'?2:0,model:1});
  const wireRows=(await lines('wire.jsonl')).filter(r=>r.phase==='request');assert.ok(wireRows.every(r=>r.path==='/api/session/prompt'),'unexpected upload');
  if(mode==='cordis') {
    const ref={attachmentId:'sha256:'+spec.image.sha256,mediaType:spec.image.mediaType,bytes:png.length,width:spec.image.width,height:spec.image.height};
    await assert.rejects(attachments.readImageRequest(ref,{width:ref.width,height:ref.height,maxBytes:png.length-1}),{code:'ATTACHMENT_PROJECTION_UNSUPPORTED'});
    const inline={type:'image',mediaType:'image/png',data:png.toString('base64')};
    await assert.rejects(attachments.admitPromptContent([inline,inline,inline]),{code:'TOO_MANY_IMAGES'});
    await assert.rejects(attachments.admitPromptContent([{...inline,mediaType:'image/jpeg'}]),{code:'IMAGE_TYPE_MISMATCH'});
    await assert.rejects(attachments.admitPromptContent([{...inline,data:Buffer.alloc(1025).toString('base64')}]),{code:'IMAGE_TOO_LARGE'});
    await assert.rejects(attachments.admitPromptContent([{...inline,data:Buffer.from('not an image').toString('base64')}]),{code:'INVALID_IMAGE'});
    // Tool-created images retain the stock normalization policy even in this same profile.
    const stock=await attachments.saveImage({data:png,mediaType:'image/png'});
    assert.notEqual(stock.attachmentId,ref.attachmentId);assert.equal(stock.mediaType,'image/webp');
    assert.equal((await attachments.readImage(stock)).ref.attachmentId,stock.attachmentId);
  }
  // The native copy from the previous turn is NOT authority to resend a missing Portal original.
  const missing=sender.prepare(seed.scope,target,pick);
  await unlink(join(process.env.DSH_HOME,'gxde','portal','hosts',hash(seed.scope.hostId),'blobs',spec.image.sha256));
  await assert.rejects(missing.send(signal()),{code:'missing'});assert.deepEqual(await counts(),successCounts);assert.deepEqual(portal.snapshot(seed.scope),originalIndex);
  report = {mode,admission:'accepted',provider:row.status,turnEnd:end.data.reason.kind,requestId:draft.requestId,
    targetSessionId:target.sessionId,observedSessionId:row.sessionId,otherSessionId:other.sessionId,observedModel:row.model,
    modelRequests:rows.length,otherSessionRequests:rows.filter(r=>r.sessionId===other.sessionId).length,textOnlyRejection:'MODEL_DOES_NOT_SUPPORT_IMAGES',
    beforeSend,beforeTargetSend,afterTargetSend:successCounts,afterMissing:await counts(),sameUserMessage:t.messageIndex===i.messageIndex,
    order:[t.type,i.type],textBytes:Buffer.byteLength(row.texts[textIndex]),textSha256:hash(row.texts[textIndex]),imageBytes:image.byteLength,imageSha256:image.sha256,
    mediaType:image.mediaType,missingOriginal:'retained',uploads:wireRows.filter(r=>r.path!=='/api/session/prompt').length};
}finally{await close();}
console.log(JSON.stringify(report));
