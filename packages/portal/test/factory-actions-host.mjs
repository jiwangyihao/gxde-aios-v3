// No desktop handler is invoked. Host actions are returned to a consumer; only an explicitly
// selected private save destination is written. The proof runs on the installed Portal plugin.
import assert from 'node:assert/strict';
import {createHook} from 'node:async_hooks';
import {createHash} from 'node:crypto';
import {access,open,readFile,unlink,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import sharp from 'sharp';
import {observePortal} from '../../../test/portal-local-proof.mjs';

const hash=b=>createHash('sha256').update(b).digest('hex');
let phase='boot';
async function refused(operation,expected='invalid') {
  try {await operation();} catch(e) {assert.equal(e.code,expected);return {code:e.code,message:e.message};}
  assert.fail('Operation unexpectedly succeeded');
}
function silentWav(){
  const b=Buffer.alloc(52,0);b.write('RIFF');b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);b.writeUInt32LE(16,16);
  b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(8000,24);b.writeUInt32LE(8000,28);b.writeUInt16LE(1,32);b.writeUInt16LE(8,34);
  b.write('data',36);b.writeUInt32LE(8,40);b.fill(128,44);return b;
}
async function verify({portal,root,scope}){
  const png=await sharp({create:{width:2,height:2,channels:3,background:'#355FA0'}}).png().toBuffer();
  const opaque=Buffer.alloc(131107,0x71);Buffer.from('Unrecognized format. Original byte stream.\n').copy(opaque);opaque[95]=0;opaque[opaque.length-1]=0xe7;
  const opaqueSmall=Buffer.from('https://paper.invalid/only-printable-bytes');
  const zip=Buffer.alloc(22);zip.writeUInt32LE(0x06054b50); // valid empty ZIP
  const doc='北京笔记\nhttps://paper.invalid/edition';
  const cases={},unknown={},denials={},entries={};let revision=portal.snapshot(scope).revision;
  const startMs=Date.now();let asyncChildStarts=0;
  const observer=createHook({init(_id,type){if(type==='PROCESSWRAP')asyncChildStarts++;}});observer.enable();
  try{
    const stage=async(key,input)=>{const r=await portal.stage(scope,input,revision);revision=r.snapshot.revision;entries[key]=r.item;};
    async function file(key,name,bytes,overrides={}){const path=join(root,'workspace',name);await writeFile(path,bytes,{flag:'wx',mode:0o600});
      const r=await portal.stageFile(scope,{path,...overrides},revision);revision=r.snapshot.revision;entries[key]=r.item;
      assert.deepEqual(r.item.blob,{sha256:hash(bytes),byteLength:bytes.length});await unlink(path);await assert.rejects(access(path),{code:'ENOENT'});}
    phase='staging';await stage('text',{kind:'text',name:'note',text:'无链接的笔记。'});
    await stage('web',{kind:'text',name:'reference',text:'https://paper.invalid/edition'});
    await stage('custom',{kind:'text',name:'catalog label',text:'magnet:?dn=Private%20edition'});
    await file('document','entry.md',Buffer.from(doc));await file('image','tile.owned',png); // original signature, not a guessed filename
    await file('audio','silence.wav',silentWav());await file('archive','empty.zip',zip);
    await file('opaque','sample.gxde-unmapped',opaque);await file('readableOpaque','printable.gxde-unmapped',opaqueSmall);
    await file('legacyOpaque','historical.png',Buffer.from([0,1,2]),{kind:'image',mediaType:'application/octet-stream'});
    await stage('unregisteredMime',{kind:'file',name:'report.pdf',mediaType:'application/x-gxde-unregistered',bytes:Buffer.from([4,0,6])});
    await stage('empty',{kind:'file',name:'empty.bin',mediaType:'application/octet-stream',bytes:Buffer.alloc(0)});
    const snap=portal.snapshot(scope);
    for(const [key,item] of Object.entries(entries)){
      phase=key;const menu=portal.actions(scope,item.id);assert.equal(new Set(menu.map(a=>a.id)).size,menu.length);
      const results={};for(const {id} of menu){const r=await portal.prepareAction(scope,item.id,id,revision);
        if(r.kind==='host-action'){assert.equal(r.action,id);assert.equal(r.requiresUserConfirmation,true);assert.equal(r.item.id,item.id);assert.deepEqual(r.scope,scope);}
        if(r.kind==='composer'){assert.equal(r.draft.status,'ready');assert.deepEqual(r.draft.scope,scope);assert.equal(r.draft.revision,revision);}
        results[id]=r;}
      cases[key]={itemId:item.id,kind:item.kind,name:item.name,mediaType:item.mediaType,blob:item.blob??null,menu,results};
    }
    assert.deepEqual(cases.text.results.copy,{kind:'clipboard',text:entries.text.text});assert.ok(cases.text.results.translate.draft.content.some(p=>p.text===entries.text.text));
    assert.ok(cases.text.results.segment.words.some(w=>w.text==='笔记'));assert.equal(cases.text.results.open_browser,undefined);
    assert.equal(cases.web.results.open_browser.url,entries.web.text);assert.deepEqual(cases.web.results.extract_links.values,[entries.web.text]);
    assert.equal(cases.custom.results.inspect_link.link.displayName,'Private edition');assert.equal(cases.custom.results.open_browser,undefined);
    assert.deepEqual(cases.document.results.extract_links.values,['https://paper.invalid/edition']);assert.equal(cases.document.results.play,undefined);
    assert.equal(cases.image.mediaType,'image/png');assert.deepEqual(cases.image.results.extract_color.values,['#355FA0']);
    assert.ok(cases.image.results.ocr.draft.content.some(p=>p.type==='image' && Buffer.from(p.data,'base64').equals(png)));assert.equal(cases.image.results.preview.action,'preview');
    assert.equal(cases.audio.mediaType,'audio/wav');assert.equal(cases.audio.results.play.action,'play');assert.equal(cases.audio.results.ocr,undefined);
    assert.equal(cases.archive.mediaType,'application/zip');assert.equal(cases.archive.results.open.action,'open');assert.equal(cases.archive.results.segment,undefined);
    const originals={opaque,readableOpaque:opaqueSmall,legacyOpaque:Buffer.from([0,1,2]),unregisteredMime:Buffer.from([4,0,6]),empty:Buffer.alloc(0)};
    for(const [key,bytes] of Object.entries(originals)){
      phase=key+'-policy';const {itemId,name,mediaType,menu,results}=cases[key];
      assert.deepEqual(menu.map(a=>[a.id,a.kind]).sort(),[['inspect_file','local'],['save_as','host']]);
      assert.deepEqual(results.inspect_file,{kind:'file-info',name,mediaType,byteLength:bytes.length,sha256:hash(bytes),headHex:bytes.subarray(0,32).toString('hex')});
      denials[key]={};for(const id of ['open','ask','ocr','describe','play','preview','todo','extract_links','extract_color','copy_path','open_browser','download'])
        denials[key][id]=await refused(()=>portal.prepareAction(scope,itemId,id,revision));
      const destination=join(root,'workspace',key+'-confirmed-copy.bin');await assert.rejects(access(destination),{code:'ENOENT'});
      const save=results.save_as;const saved=portal.readBytes(save.scope,save.item.id);assert.deepEqual(saved,bytes);
      await writeFile(destination,saved,{mode:0o600,flag:'wx'});const disk=await readFile(destination);assert.deepEqual(disk,bytes);
      unknown[key]={copyBy:'test consumer after confirmation, using gxdePortal.readBytes',destination,byteLength:disk.length,sha256:hash(disk)};
    }
    phase='alternate-entry';const pick={itemIds:[entries.opaque.id],expectedRevision:revision};
    const namedDraft=await refused(()=>portal.projectDraft(scope,{...pick,action:'ask'}));
    const namedSubmission=await refused(()=>portal.materializeSubmission(scope,{...pick,action:'ask',uploadFileIds:pick.itemIds}));
    const mixed=await refused(()=>portal.projectDraft(scope,{...pick,itemIds:[entries.text.id,...pick.itemIds],action:'ask'}));
    const explicitAttachment=portal.projectDraft(scope,{...pick,uploadFileIds:pick.itemIds});assert.equal(explicitAttachment.status,'requires-upload');
    assert.deepEqual(explicitAttachment.pendingFiles.map(p=>p.itemId),pick.itemIds);
    phase='integrity';const item=entries.opaque, path=join(process.env.DSH_HOME,'gxde','portal','hosts',hash(scope.hostId),'blobs',item.blob.sha256);
    const offset=opaque.length-1,handle=await open(path,'r+');try{await handle.write(Buffer.from([opaque[offset]^1]),0,1,offset);}finally{await handle.close();}
    const damaged=await readFile(path);assert.deepEqual(damaged.subarray(0,32),opaque.subarray(0,32));assert.notEqual(hash(damaged),hash(opaque));
    const tamper={offset,changedDigest:hash(damaged),unchangedPrefixHex:damaged.subarray(0,32).toString('hex'),
      inspect:await refused(()=>portal.prepareAction(scope,item.id,'inspect_file',revision),'corrupt'),readForSave:await refused(()=>portal.readBytes(scope,item.id),'corrupt')};
    assert.deepEqual(portal.snapshot(scope),snap);assert.equal(asyncChildStarts,0);
    return {entry:'Installed gxdePortal.stage / stageFile → actions → prepareAction',cases,unknown,denials,namedDraft,namedSubmission,mixed,
      separateAttachmentStatus:explicitAttachment.status,tamper,execWindow:{pid:process.pid,startMs,endMs:Date.now(),asyncChildStarts},
      limits:'Private Linux Host only. A host-action is a handoff, not a desktop launch or a completed Qt save. No Qt click, drop, clipboard, media playback or model inference.'};
  }finally{observer.disable();}
}
try{const report=await observePortal(verify);console.log('GXDE_FACTORY_OBSERVED '+JSON.stringify(report));}
catch(e){const line=String(e?.stack).match(/(?:factory-actions-host|portal-local-proof)\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_FACTORY_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
