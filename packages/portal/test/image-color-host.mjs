import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { access,readFile,unlink,writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';
import { observePortal } from '../../../test/portal-local-proof.mjs';

const hash=b=>createHash('sha256').update(b).digest('hex');let stage='boot';
const {bin}=JSON.parse(await readFile(new URL('../package.json',import.meta.url),'utf8'));
const cliFile=fileURLToPath(new URL('../'+bin['gxde-image-color'],import.meta.url));
function cli(input){const p=spawnSync(process.execPath,[cliFile],{input,encoding:'utf8',timeout:3500,maxBuffer:8192});assert.ifError(p.error);assert.equal(p.signal,null);
  return {code:p.status,stdout:p.stdout,stderr:p.stderr};}
const sea=[37,110,165,255],amber=[225,122,47,255],clear=[173,16,80,0];
async function raster(pixels){return sharp(Buffer.from(pixels.flat()),{raw:{width:pixels.length,height:1,channels:4}}).png().toBuffer();}
// A two-frame 1x1 GIF89a: global colors #256EA5 and #E17A2F, one LZW literal per frame.
const gif=Buffer.from('47494638396101000100800000256ea5e17a2f'+
  '21f904000a0000002c0000000001000100000202440100'+'21f904000a0000002c00000000010001000002024c01003b','hex');
try{const report=await observePortal(async({portal,scope,root})=>{
  const cases={},rejected={};let revision=portal.snapshot(scope).revision;
  const [one,two,tie,tieReverse,weighted,invisible]=await Promise.all([
    raster([amber,sea,sea,sea,sea,sea,clear,clear]),raster([sea,amber,amber,amber,amber,amber,clear,clear]),raster([amber,sea]),raster([sea,amber]),
    raster([[32,96,160,255],[44,108,172,128],[225,122,47,100],[225,122,47,100],[225,122,47,100],...Array(10).fill(clear)]),raster([clear,clear])]);
  const grey=sharp({create:{width:4,height:4,channels:3,background:{r:77,g:77,b:77}}});
  const jpeg=await grey.clone().jpeg({quality:100}).toBuffer(),webp=await grey.clone().webp({lossless:true}).toBuffer();
  async function select(bytes,name){const source=join(root,'workspace',name);await writeFile(source,bytes,{flag:'wx',mode:0o600});
    const row=await portal.stageFile(scope,{path:source},revision);revision=row.snapshot.revision;assert.equal(row.item.blob.sha256,hash(bytes));
    await unlink(source);await assert.rejects(access(source),{code:'ENOENT'});return row.item;}
  async function check(label,original,name,expected){stage=label;const item=await select(original,name),menu=portal.actions(scope,item.id),action=menu.find(a=>a.id==='extract_color');
    assert.equal(action?.kind,'local');const before=portal.snapshot(scope);const runs=[];
    for(let i=0;i<2;i++){const r=await portal.prepareAction(scope,item.id,action.id,revision);assert.deepEqual(r,{kind:'text-result',values:[expected]});runs.push(r);}
    const output=cli(original);assert.deepEqual(output,{code:0,stdout:expected+'\n',stderr:''});assert.deepEqual(portal.snapshot(scope),before);assert.deepEqual(portal.readBytes(scope,item.id),original);
    cases[label]={name:item.name,itemId:item.id,mime:item.mediaType,revision,encodedBase64:original.toString('base64'),sha256:hash(original),action,runs,cli:output};return item;}
  await check('majority-sea',one,'same.png','#256EA5');await check('majority-amber',two,'same.png','#E17A2F');
  await check('tie',tie,'tie.png','#256EA5');await check('reversed-tie',tieReverse,'tie.png','#256EA5');
  await check('opacity-weighted',weighted,'alpha.png','#2464A4');await check('first-gif-frame',gif,'two.gif','#256EA5');
  await check('jpeg',jpeg,'gray.jpg','#4D4D4D');const last=await check('webp',webp,'gray.webp','#4D4D4D');
  for(const [label,bytes] of [['transparent',invisible],['truncated',one.subarray(0,12)]]){stage=label;
    const item=await select(bytes,'bad.png'),snap=portal.snapshot(scope);const action=portal.actions(scope,item.id).find(a=>a.id==='extract_color');assert.ok(action);
    let error;try{await portal.prepareAction(scope,item.id,action.id,revision);}catch(e){error={code:e.code,message:e.message};}
    assert.equal(error?.code,'invalid');const output=cli(bytes);assert.equal(output.code,1);assert.equal(output.stdout,'');assert.deepEqual(portal.snapshot(scope),snap);
    rejected[label]={itemId:item.id,sha256:hash(bytes),error,cli:output};}
  stage='scope-and-format';await assert.rejects(portal.prepareAction(scope,last.id,'extract_color',revision-1),{code:'revision'});
  await assert.rejects(portal.prepareAction({...scope,sessionId:null},last.id,'extract_color',0),{code:'missing'});
  const svg=await select(Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>'),'drawing.svg');assert.ok(!portal.actions(scope,svg.id).some(a=>a.id==='extract_color'));
  await assert.rejects(portal.prepareAction(scope,svg.id,'extract_color',revision),{code:'invalid'});
  const result=cli(Buffer.from('https://not-a-file.invalid/image.png'));assert.equal(result.code,1);assert.equal(result.stdout,'');
  return {cases,rejected,unsupportedInput:result,entry:'gxdePortal.stageFile / actions / await prepareAction; installed CLI from package.bin, original bytes on stdin',limits:'No Qt-menu claim.'};
});console.log('GXDE_FACTORY_OBSERVED '+JSON.stringify(report));}catch(e){const line=String(e?.stack).match(/(?:image-color-host|portal-local-proof)\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_FACTORY_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
