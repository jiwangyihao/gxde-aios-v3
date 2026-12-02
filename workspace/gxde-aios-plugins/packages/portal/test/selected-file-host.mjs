// File-only acceptance. No image fixture, public provider, or private user files.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {existsSync} from 'node:fs';
import {readFile,unlink,writeFile} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {startPortalHost} from '../../../test/portal-host.mjs';

const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const root=resolve('selected-file-host');
const {ctx,ready,close}=await startPortalHost(root);
try {
  const portal=ctx.get('gxdePortal'),sender=ctx.get('gxdePortalSend'),sessions=ctx.get('sessionController');
  const source={hostId:ready.hostId,workspaceId:null,sessionId:null};
  const target={hostId:ready.hostId,workspaceId:ready.workspaceId,sessionId:ready.targetSessionId};
  const signal=()=>AbortSignal.timeout(7000);
  const lines=async name=>(await readFile(join(root,name),'utf8')).trim().split('\n').filter(Boolean).map(s=>JSON.parse(s));
  const counts=async()=>{
    const rows=await lines('receive.jsonl'),wire=(await lines('wire.jsonl')).filter(e=>e.phase==='request');
    return {models:rows.length,other:rows.filter(r=>r.sessionId===ready.otherSessionId).length,http:wire.length,
      uploads:wire.filter(r=>r.path==='/api/session/uploadFileBinary'||r.path==='/api/fileUploads/upload').length};
  };
  const cursors=async()=>Promise.all([ready.targetSessionId,ready.otherSessionId].map(async sessionId=>(await sessions.state({sessionId},signal())).cursor));
  const start=await counts(),initialCursors=await cursors();assert.deepEqual(start,{models:0,other:0,http:0,uploads:0});
  const before=()=>portal.snapshot(source);const label='chosen-note.txt';
  const body=Buffer.from('  逐字保存  F018\tα🙂\r\nsecond line, two spaces  \n\n','utf8');
  const binaryMarker='BINARY_PAYLOAD_NOT_SUBMITTED', largeMarker='OVERSIZE_NOT_SUBMITTED', invalidMarker='INVALID_TEXT_NOT_SUBMITTED';
  const binary=Buffer.concat([Buffer.from([0,255,128,1]),Buffer.from(binaryMarker)]);
  const oversize=Buffer.alloc(512*1024+1,0x5a);oversize.write(largeMarker);
  const invalid=Buffer.concat([Buffer.from([0xc3,0x28,0]),Buffer.from(invalidMarker)]);
  const filePath=name=>join(root,'workspace',name);
  // Data is acquired only by an explicit stageFile, never by interpreting the manual path below.
  const stage=async(name,bytes)=>{
    const path=filePath(name);await writeFile(path,bytes,{flag:'wx',mode:0o600});
    return (await portal.stageFile(source,{path},before().revision,signal())).item;
  };
  const note=await stage(label,body),bin=await stage('payload.bin',binary),large=await stage('long.txt',oversize),bad=await stage('broken.txt',invalid);
  const lost=await stage('missing-after-selection.txt',Buffer.from('Synthetic missing original.'));
  const decoy='UNSELECTED_FILE_BODY';const neverSelected=filePath('not-selected.txt');await writeFile(neverSelected,decoy);
  const manual='手工输入，不作附件解释。\n[文件] '+neverSelected+'\n';
  const index=before();const nativeCopy=item=>existsSync(ctx.get('attachments').fileHostPath({attachmentId:'sha256:'+item.blob.sha256,bytes:item.blob.byteLength,name:item.name}));
  await assert.rejects(portal.stageFile(source,{path:filePath('not-present.txt')},index.revision),{code:'missing'});assert.deepEqual(before(),index);
  await unlink(filePath(label)); // saved original is available even though the selection's old path is not.
  assert.deepEqual(portal.readBytes(source,note.id),body);
  const choices=[note,bin,large,bad]; const share=[];
  const selection={itemIds:choices.map(i=>i.id),expectedRevision:index.revision,text:manual,uploadFileIds:share};
  const discarded=sender.prepare(source,target,selection);assert.equal(discarded.discard(),true);await assert.rejects(discarded.send(),{code:'closed'});
  const chosen={...target};const draft=sender.prepare(source,chosen,selection);chosen.sessionId=ready.otherSessionId;share.push(bin.id);
  assert.ok(choices.every(i=>!nativeCopy(i)));const afterDraft=await counts();assert.deepEqual(afterDraft,start);assert.deepEqual(await cursors(),initialCursors);
  // A later missing file must fail preflight even if an earlier file WAS explicitly authorized for upload.
  const missing=sender.prepare(source,target,{...selection,itemIds:[bin.id,lost.id],uploadFileIds:[bin.id]});
  await unlink(join(process.env.DSH_HOME,'gxde','portal','hosts',hash(source.hostId),'blobs',lost.blob.sha256));
  await assert.rejects(missing.send(signal()),{code:'missing'});assert.equal(nativeCopy(bin),false);
  assert.ok(existsSync(filePath(lost.name)),'Never fall back to an existing but unselected replacement/original path');
  const afterMissing=await counts();assert.deepEqual(afterMissing,start);assert.deepEqual(await cursors(),initialCursors);assert.deepEqual(before(),index);

  const receipt=await draft.send(signal());assert.deepEqual(receipt,{status:'admitted',target,requestId:draft.requestId});
  const idle=await sessions.wait({sessionId:target.sessionId,timeoutMs:6000},signal());assert.equal(idle.reason,'idle');
  assert.ok(JSON.stringify(idle.output.records).includes(ready.reply));
  const page=await sessions.events({address:{kind:'session',sessionId:target.sessionId},maxMessages:100},signal());
  const event=page.records.find(r=>r.event.type==='user/message'&&r.event.data.source?.rpcId===draft.requestId)?.event;
  assert.ok(event,'No native committed user message for the submitted request');
  const blocks=event.data.content;assert.ok(blocks.every(p=>p.type==='text'));assert.equal(blocks[0].text,manual);
  const header='【附件】'+label+'\n';assert.equal(blocks[1].text,header+body.toString('utf8'));
  assert.equal(blocks.length,5);
  for(const [i,item] of [bin,large,bad].entries()){
    const ref=blocks[i+2].text;for(const fact of [item.name,item.mediaType,String(item.blob.byteLength),item.id,item.blob.sha256])assert.ok(ref.includes(fact));
    assert.match(ref,/reference only/i);assert.ok(!ref.includes(filePath(item.name)));
  }
  const [row,...extra]=await lines('receive.jsonl');assert.equal(extra.length,0);assert.equal(row.sessionId,target.sessionId);
  assert.equal(row.status,'accepted');assert.equal(row.toolCount,0);assert.deepEqual(row.images,[]);
  // pi-ai joins text parts within each user message. Other native context messages are not this submission.
  const projected=blocks.map(p=>p.text).join('');
  const messages=new Map();
  for(const p of row.content) { assert.equal(p.type,'text');messages.set(p.messageIndex,(messages.get(p.messageIndex)??'')+row.texts[p.textIndex]); }
  const matching=[...messages.values()].filter(s=>s.startsWith(manual));assert.deepEqual(matching,[projected]);
  const receivedBody=Buffer.from(matching[0].slice(manual.length+header.length,manual.length+header.length+body.toString('utf8').length));
  assert.deepEqual(receivedBody,body);
  for(const forbidden of [decoy,binaryMarker,binary.toString('base64'),largeMarker,invalidMarker,'\ufffd',filePath(label)])assert.ok(row.texts.every(s=>!s.includes(forbidden)));
  const afterSend=await counts();assert.deepEqual(afterSend,{models:1,other:0,http:0,uploads:0});assert.equal((await cursors())[1],initialCursors[1]);
  const allUnuploaded=choices.every(i=>!nativeCopy(i));assert.ok(allUnuploaded);assert.deepEqual(before(),index);
  console.log(JSON.stringify({branch:'portal-selected-file-default',targetSessionId:target.sessionId,observedSessionId:row.sessionId,otherSessionId:ready.otherSessionId,
    requestId:receipt.requestId,nativeSourceRpcId:event.data.source.rpcId,nativeContentTypes:blocks.map(p=>p.type),manualUnchanged:blocks[0].text===manual,
    selectedText:{file:label,mime:note.mediaType,originalBytes:body.length,receivedBytes:receivedBody.length,originalSha256:hash(body),receivedSha256:hash(receivedBody)},
    references:[bin,large,bad].map(i=>({name:i.name,bytes:i.blob.byteLength,mime:i.mediaType,sha256:i.blob.sha256})),
    selectedFilesNotUploaded:allUnuploaded,sourceSnapshotRetained:true,initial:start,afterDraft,afterMissing,afterSend}));
}finally{await close();}
