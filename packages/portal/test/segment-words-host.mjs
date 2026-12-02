import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {access,unlink,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {observePortal} from '../../../test/portal-local-proof.mjs';

let stage='inputs';
try {
  const samples={chinese:'我爱北京天安门。上海，北京。',mixed:'中文 GXDE42\tCafe\u0301，🚀 𠀀 北京\r\nGXDE42 3.14！',
    empty:'',nonwords:'\r\n　，。🚀！',file:'\uFEFF上海\r\n北京，Cafe\u0301 和 GXDE42。',emptyFile:'',beyondOldLimit:' '.repeat(20001)+'北京'};
  stage='system-icu';const child=spawnSync('/usr/bin/python3',['-I','-S','-B',fileURLToPath(new URL('./icu-word-oracle.py',import.meta.url))],
    {input:JSON.stringify(samples),encoding:'utf8',timeout:3500,maxBuffer:512*1024});assert.ifError(child.error);
  assert.equal(child.status,0,'Actual system ICU word-break bindings are required; no fallback');const comparison=JSON.parse(child.stdout);
  const report=await observePortal(async({scope,root,portal})=>{
    const cases={};let revision=portal.snapshot(scope).revision;
    for(const [key,source] of Object.entries(samples)){
      stage=key;let staged;const file=key==='file'||key==='emptyFile';const bytes=Buffer.from(source);
      if(file){const path=join(root,'workspace','文件名不是输入.txt');await writeFile(path,bytes,{mode:0o600,flag:'wx'});
        staged=await portal.stageFile(scope,{path},revision);await unlink(path);await assert.rejects(access(path),{code:'ENOENT'});
        assert.deepEqual(portal.readBytes(scope,staged.item.id),bytes);
      }else{staged=await portal.stage(scope,{kind:'text',text:source,name:'选择的原文'},revision);assert.equal(staged.item.text,source);}
      revision=staged.snapshot.revision;const menu=portal.actions(scope,staged.item.id);const action=menu.find(a=>a.id==='segment');assert.equal(action?.kind,'local');
      const result=await portal.prepareAction(scope,staged.item.id,action.id,revision);assert.equal(result.kind,'word-segments');assert.equal(result.unit,'utf16');
      assert.deepEqual(result.words,comparison.words[key],key+': independent ICU boundaries differ');let end=0;
      for(const w of result.words){assert.ok(Number.isInteger(w.start)&&Number.isInteger(w.end)&&w.start>=end&&w.end>w.start&&w.end<=source.length);
        assert.equal(source.slice(w.start,w.end),w.text);assert.ok(w.text.isWellFormed());end=w.end;}
      if(key==='chinese'){assert.ok(result.words.length>3 && result.words.some(w=>w.text==='北京'));assert.ok(!result.words.some(w=>w.text.includes('。')));}
      if(key==='mixed'){assert.equal(result.words.filter(w=>w.text==='GXDE42').length,2);assert.ok(result.words.some(w=>w.text==='Cafe\u0301'));
        assert.ok(result.words.some(w=>w.text==='𠀀' && w.end-w.start===2));assert.ok(result.words.some(w=>w.text==='3.14'));}
      if(['empty','emptyFile','nonwords'].includes(key))assert.deepEqual(result.words,[]);
      if(key==='beyondOldLimit')assert.deepEqual(result.words,[{text:'北京',start:20001,end:20003}]);
      assert.deepEqual(portal.snapshot(scope),staged.snapshot);cases[key]={source,sha256:createHash('sha256').update(bytes).digest('hex'),
        itemId:staged.item.id,kind:staged.item.kind,revision,action,result,independentWords:comparison.words[key]};
    }
    stage='invalid-file';const bad=await portal.stage(scope,{kind:'file',mediaType:'text/plain',name:'不可解码.txt',bytes:Buffer.from([0xff,0xfe,0x20,0x41])},revision);
    let invalidFile;try{await portal.prepareAction(scope,bad.item.id,'segment',bad.snapshot.revision);}catch(e){invalidFile={code:e.code,message:e.message};}
    assert.equal(invalidFile?.code,'invalid');assert.deepEqual(portal.snapshot(scope),bad.snapshot);
    return {entry:'gxdePortal.stage/stageFile → actions → prepareAction(segment)',icu:{node:process.versions.icu,unicode:process.versions.unicode,
      resolved:new Intl.Segmenter('zh',{granularity:'word'}).resolvedOptions(),reference:{library:comparison.library,version:comparison.version,locale:comparison.locale,breakType:comparison.breakType}},
      cases,invalidFile,limits:'Only these inputs on this Node and system ICU. No claim for another dictionary, Qt results, or a machine missing ICU.'};
  });console.log('GXDE_FACTORY_OBSERVED '+JSON.stringify(report));
}catch(e){const line=String(e?.stack).match(/(?:segment-words-host|portal-local-proof)\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_FACTORY_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
