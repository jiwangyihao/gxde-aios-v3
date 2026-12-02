import assert from 'node:assert/strict';
import { createHook } from 'node:async_hooks';
import { observePortal } from '../../../test/portal-local-proof.mjs';

let stage='boot';
try {const report=await observePortal(async({portal,scope})=>{
  let revision=portal.snapshot(scope).revision,childStarts=0;const cases={};
  const watch=createHook({init(_id,type){if(type==='PROCESSWRAP')childStarts++;}});watch.enable();
  try{
    const encode=(s,encoding='base64')=>Buffer.from(s,'utf8').toString(encoding);
    const thunder=s=>'thunder://'+encode(s),target='HtTpS://collection.invalid/%E5%8E%9F%E5%9B%BE.PNG?edition=2#plate';
    const ftp='ftp://owned.invalid/media/clip.FLAC?note=~~~';
    const encodedURLSafe=encode('AA'+ftp+'ZZ','base64url');assert.match(encodedURLSafe,/[-_]/);
    const specs=[
      ['path-not-query','  https://SHELF.invalid/plates/Map.JpG?name=notes.pdf  ',{kind:'http',fileType:'image',extension:'jpg',displayName:'Map.JpG',webUrl:'https://shelf.invalid/plates/Map.JpG?name=notes.pdf'}],
      ['page','https://shelf.invalid/?name=book.pdf',{fileType:'page',extension:null,displayName:'shelf.invalid'}],
      ['www','www.shelf.invalid/Filed.PDF',{kind:'http',fileType:'document',webUrl:'https://www.shelf.invalid/Filed.PDF'}],
      ['archive','https://shelf.invalid/a/Tar.Zst#image.png',{fileType:'archive',extension:'zst'}],
      ['code','http://shelf.invalid/code%2ECPP',{fileType:'code',displayName:'code.CPP'}],
      ['video','https://shelf.invalid/movie.m4v',{fileType:'video'}],
      ['unknown-extension','http://shelf.invalid/raw.unmapped',{fileType:'unknown',extension:'unmapped'}],
      ['direct-ftp',ftp,{kind:'standard',scheme:'ftp',fileType:'audio',webUrl:null}],
      ['magnet','magnet:?xt=urn:btih:'+('ab'.repeat(20))+'&dn=%E6%A1%A3%E6%A1%88%20A+B',{kind:'custom',scheme:'magnet',displayName:'档案 A+B',fileType:null}],
      ['magnet-no-name','magnet:?xt=urn:btih:'+('cd'.repeat(20)),{displayName:null,scheme:'magnet'}],
      ['ed2k','ed2k://|file|Atlas%20Book.epub|8|'+('01'.repeat(16))+'|/',{kind:'custom',scheme:'ed2k',displayName:'Atlas Book.epub'}],
      ['spk','spk://catalog/amber',{kind:'custom',scheme:'spk',displayName:'amber'}],
      ['unknown-scheme','owned-catalog://local/book',{kind:'custom',scheme:'owned-catalog',displayName:'book'}],
      ['file','file:///private-example/never-read.txt',{kind:'standard',scheme:'file',webUrl:null}],
      ['mail','mailto:reader@paper.invalid',{kind:'standard',scheme:'mailto',displayName:'reader@paper.invalid'}],
      ['tel','tel:+12025550123',{kind:'standard',scheme:'tel'}],
      ['thunder','ThUnDeR://'+encode('AA'+target+'ZZ'),{kind:'custom',scheme:'thunder',decodedUrl:target,displayName:'原图.PNG',extension:'png',fileType:'image'}],
      ['thunder-url-safe','THUNDER://'+encodedURLSafe,{kind:'custom',scheme:'thunder',decodedUrl:ftp,fileType:'audio'}],
      ['thunder-unwrapped',thunder(target),{decodedUrl:target,fileType:'image'}],
      ...Object.entries({junk:'thunder://Q#==',padding:'thunder://'+encode('AA'+target+'ZZ')+'===',utf8:'thunder://'+Buffer.from([0xff,0xfe]).toString('base64'),
        missingEnd:thunder('AA'+target),relative:thunder('../file.pdf'),absentHost:thunder('AAhttps:///paper.pdfZZ'),malformedEscape:thunder('AAhttps://shelf.invalid/%G1ZZ'),
        notTransport:thunder('AAmailto:reader@paper.invalidZZ'),credentials:thunder('AAhttps://sample:example@shelf.invalid/pageZZ'),empty:'thunder://'}).map(([key,raw])=>[key,raw,{kind:'custom',scheme:'thunder',decodeStatus:'invalid',displayName:null,fileType:null}]),
    ];
    for(const [key,raw,expected] of specs){stage=key;
      const {item,snapshot}=await portal.stage(scope,{kind:'text',text:raw},revision);revision=snapshot.revision;
      const menu=portal.actions(scope,item.id).map(a=>a.id);assert.ok(menu.includes('inspect_link'));
      const run=a=>portal.prepareAction(scope,item.id,a,revision);const result=await run('inspect_link'),copied=await run('copy');
      assert.equal(result.kind,'link-info');assert.equal(result.link.raw,raw);assert.deepEqual(copied,{kind:'clipboard',text:raw});
      for(const [field,value] of Object.entries(expected))assert.equal(result.link[field],value,key+':'+field);
      const decoded=expected.decodedUrl??null, decodeStatus=expected.decodeStatus??(decoded?'decoded':'not-applicable');
      assert.equal(result.link.decodeStatus,decodeStatus);assert.equal(result.link.decodedUrl,decoded);
      assert.equal(menu.includes('decode'),!!decoded);assert.equal(menu.includes('copy_decoded'),!!decoded);
      let decodedResult=null,decodedCopy=null,refusal=null;
      if(decoded){decodedResult=await run('decode');decodedCopy=await run('copy_decoded');assert.deepEqual(decodedResult,{kind:'text-result',values:[decoded]});assert.deepEqual(decodedCopy,{kind:'clipboard',text:decoded});}
      else if(decodeStatus==='invalid'){try{await run('decode');}catch(e){refusal=e.code;}assert.equal(refusal,'invalid');
        await assert.rejects(run('copy_decoded'),{code:'invalid'});}
      if(result.link.kind!=='http'){assert.equal(result.link.webUrl,null);assert.ok(!menu.includes('open_browser') && !menu.includes('download'));}
      assert.deepEqual(portal.snapshot(scope),snapshot);cases[key]={itemId:item.id,revision,result,copied,decodedResult,decodedCopy,refusal,menu};
    }
    const nonLinks=[];for(const raw of ['catalogue entry', 'https:///missing-authority','http:host-without-slashes','www.','https://a.invalid/one\nhttps://b.invalid/two']){
      stage='non-link';const {item,snapshot}=await portal.stage(scope,{kind:'text',text:raw},revision);revision=snapshot.revision;
      const menu=portal.actions(scope,item.id).map(a=>a.id);assert.ok(!menu.includes('inspect_link') && !menu.includes('decode') && !menu.includes('download'));
      await assert.rejects(portal.prepareAction(scope,item.id,'inspect_link',revision),{code:'invalid'});
      const copied=await portal.prepareAction(scope,item.id,'copy',revision);assert.deepEqual(copied,{kind:'clipboard',text:raw});nonLinks.push({raw,itemId:item.id,menu,copied});
    }
    assert.equal(childStarts,0);return {entry:'Cordis gxdePortal.actions / prepareAction; no external handler invocation',cases,nonLinks,observedAsyncChildStarts:childStarts};
  }finally{watch.disable();}
});console.log('GXDE_FACTORY_OBSERVED '+JSON.stringify(report));}catch(e){const line=String(e?.stack).match(/(?:inspect-link-host|portal-local-proof)\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_FACTORY_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
