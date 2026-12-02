import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { access,unlink,writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { observePortal } from '../../../test/portal-local-proof.mjs';

const hash=b=>createHash('sha256').update(b).digest('hex');
let stage='isolation',listener,origin,connections=0;const hits=[];
try{
  const report=await observePortal(async({portal,root,scope})=>{
    stage='listen';listener=createServer((req,res)=>{hits.push({method:req.method,path:req.url});res.writeHead(204,{connection:'close'}).end();});
    listener.on('connection',()=>++connections);listener.listen(0,'127.0.0.1');await once(listener,'listening');
    origin='http://127.0.0.1:'+listener.address().port;
    const local=origin+'/notes_(blue)',web='https://library.invalid/案卷?pick=1&keep=%2F#chapter',alias='www.shelf.invalid/Section-2',mail='team%notes+blue@paper.invalid',v6='http://[::1]';
    const expected=[local,web,alias,mail,v6];
    const text=['候选 ('+local+'). 第二次 '+local+'。','来源【'+web+'】这段说明不是网址。',
      '别名：'+alias+'，邮箱：'+mail+'；重复邮箱：'+mail+'。','再次引用 <'+web+'> 以及 ['+v6+'].',
      '这句不是候选：ftp://unused.invalid/page；http://，www.；not-an-address@。'].join('\n');
    let revision=portal.snapshot(scope).revision;const cases={};
    async function stagedText(body,name='手工选择的文字'){
      const row=await portal.stage(scope,{kind:'text',text:body,name},revision);revision=row.snapshot.revision;return row.item;}
    async function stagedFile(bytes,name){const path=join(root,'workspace',name);await writeFile(path,bytes,{mode:0o600,flag:'wx'});
      const row=await portal.stageFile(scope,{path},revision);revision=row.snapshot.revision;assert.equal(row.item.blob.sha256,hash(bytes));
      await unlink(path);await assert.rejects(access(path),{code:'ENOENT'});return row.item;}
    async function observe(item,original,expected,limitCase=false){
      const menu=portal.actions(scope,item.id),action=menu.find(a=>a.id==='extract_links');assert.equal(action?.kind,'local');const snap=portal.snapshot(scope);
      const result=await portal.prepareAction(scope,item.id,action.id,revision);assert.deepEqual(result,{kind:'text-result',values:expected});
      assert.deepEqual(portal.snapshot(scope),snap);
      let last=-1;const spans=result.values.map(value=>{const start=original.indexOf(value);assert.ok(start>last);last=start;
        const end=start+value.length;assert.equal(original.slice(start,end),value);return {start,end};});
      return {kind:item.kind,name:item.name,itemId:item.id,revision,mediaType:item.mediaType,action,result,spans,
        ...(limitCase?{bytes:Buffer.byteLength(original),tail:original.trimStart() }:{original}),sha256:hash(original)};
    }
    stage='staged-text';cases.text=await observe(await stagedText(text),text,expected);
    stage='file-original';const notebook=mail+'\r\n['+v6+'] '+alias+'；'+local+'。'+mail+'。';
    cases.file=await observe(await stagedFile(Buffer.from(notebook),'www.filename-only.invalid.txt'),notebook,[mail,v6,alias,local]);
    stage='empty-and-invalid';const none='本地工作笔记，只有编号 42；不包含候选。';const empty=await stagedText(none,'www.name-only.invalid');
    assert.ok(!portal.actions(scope,empty.id).some(a=>a.id==='extract_links'));await assert.rejects(portal.prepareAction(scope,empty.id,'extract_links',revision),{code:'invalid'});
    cases.noMatchFile=await observe(await stagedFile(Buffer.from(none),'www.not-the-body.invalid.txt'),none,[]);
    const bad=await stagedFile(Buffer.concat([Buffer.from([0xff]),Buffer.from(local)]),'broken.txt');let invalid;
    try{await portal.prepareAction(scope,bad.id,'extract_links',revision);}catch(e){invalid={code:e.code,message:e.message};}assert.equal(invalid?.code,'invalid');
    stage='size-and-type';const bytes=512*1024,atLimit=' '.repeat(bytes-Buffer.byteLength(alias))+alias;
    cases.atLimit=await observe(await stagedFile(Buffer.from(atLimit),'boundary.txt'),atLimit,[alias],true);
    for(const [data,name] of [[Buffer.from(atLimit+' '),'over-limit.txt'],[Buffer.from(web),'no-text.pdf']]){
      const excluded=await stagedFile(data,name);assert.ok(!portal.actions(scope,excluded.id).some(a=>a.id==='extract_links'));
      await assert.rejects(portal.prepareAction(scope,excluded.id,'extract_links',revision),{code:'invalid'});}
    assert.equal(connections,0);assert.deepEqual(hits,[]);stage='end-measurement';
    return {entry:'gxdePortal.actions / await prepareAction(extract_links)',cases,invalid,observedEndpoint:local,
      during:{connections,requests:[...hits]},limits:'W3 local factory; does not claim a Qt dialog or browser callback.'};
  });
  // Outside the observation window. Never request an extracted URL; positively establish the receiver is reachable.
  stage='receiver-control';assert.equal(connections,0);assert.deepEqual(hits,[]);
  const response=await fetch(origin+'/receiver-control-only',{method:'HEAD',redirect:'error',signal:AbortSignal.timeout(1500)});assert.equal(response.status,204);
  assert.equal(connections,1);assert.deepEqual(hits,[{method:'HEAD',path:'/receiver-control-only'}]);
  report.receiverControlAfter={connections,requests:[...hits],status:response.status};console.log('GXDE_FACTORY_OBSERVED '+JSON.stringify(report));
}catch(e){const line=String(e?.stack).match(/(?:extract-links-host|portal-local-proof)\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_FACTORY_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;
}finally{if(listener?.listening)await new Promise((res,rej)=>listener.close(e=>e?rej(e):res()));}
