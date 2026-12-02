import {expect,test} from 'bun:test';
import {randomUUID} from 'node:crypto';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F140: native settings reject unsupported sampling defaults before persistence; warm and cold wire requests retain the supported output cap',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-sampling-')),home=join(root,'private-home'),fixture=join(root,'receiver.json'),token=randomUUID();
  const wire:{marker:string;model:string;wireParams:Record<string,unknown>}[]=[];let bad=0;
  const server=Bun.serve({hostname:'127.0.0.1',port:0,async fetch(req){
    if(req.method!=='POST' || new URL(req.url).pathname!=='/v1/chat/completions' || req.headers.get('authorization')!=='Bearer '+token){bad++;return new Response(null,{status:403});}
    const body=await req.json() as {model:string;stream:boolean;messages:{role:string;content:string|{text?:string}[]}[]}&Record<string,unknown>;
    let marker: string | undefined;
    const isMarker = (s: string) => /^sampling-(?:hot|cold|one-shot)-[a-f\d-]+$/.test(s);
    for (const message of body.messages) {
      if (message.role !== 'user') continue;
      if (typeof message.content === 'string') {
        if (isMarker(message.content)) marker = message.content;
      } else {
        for (const part of message.content) if (part.text && isMarker(part.text)) marker = part.text;
      }
    }
    if(!body.stream || body.model!=='paper-sampler' || !marker){bad++;return new Response(null,{status:400});}
    const wireParams=Object.fromEntries(['temperature','top_p','topP','max_tokens','max_completion_tokens'].filter(k=>Object.hasOwn(body,k)).map(k=>[k,body[k]]));wire.push({marker,model:body.model,wireParams});
    const chunk=(delta:object,finish_reason:'stop'|null)=>'data: '+JSON.stringify({id:'fixture-sampling',object:'chat.completion.chunk',created:1700000000,model:body.model,choices:[{index:0,delta,finish_reason}]})+'\n\n';
    return new Response(chunk({role:'assistant',content:'Ack '+marker},null)+chunk({},'stop')+'data: [DONE]\n\n',{headers:{'content-type':'text/event-stream'}});
  }});
  try{await mkdir(home,{mode:0o700});await writeFile(fixture,JSON.stringify({origin:server.url.origin,token}),{flag:'wx',mode:0o600});
    const prefix='GXDE_SAMPLING ',script=new URL('./sampling-settings-host.mjs',import.meta.url);
    const run=async(args:string[])=>JSON.parse((await contextProofOutput(script,home,prefix,args)).slice(prefix.length));
    const hot=await run(['hot',fixture]);const cold=await run(['cold',fixture,hot.sessionId]);
    expect(cold.pid).not.toBe(hot.pid);expect(cold.sessionId).toBe(hot.sessionId);expect(cold.persisted.file.sha256).toBe(hot.persisted.file.sha256);
    for(const key of ['row-temperature','row-top-p','snake-case','atomic','route-temperature','catalog-override']){
      expect(hot.writes[key].code).toBe('settings/rejected');expect(hot.writes[key].after).toEqual(hot.writes[key].before);}
    expect(wire.map(r=>r.marker)).toEqual([hot.turn.marker,hot.oneShot.marker,cold.turn.marker]);
    expect(wire.map(r=>r.wireParams)).toEqual([{max_completion_tokens:73},{max_completion_tokens:61,temperature:0.31},{max_completion_tokens:73}]);expect(bad).toBe(0);
    if(process.env.GXDE_SAMPLING_EVIDENCE_DIR){const out=resolve(process.env.GXDE_SAMPLING_EVIDENCE_DIR);await mkdir(out,{mode:0o700,recursive:true});
      await writeFile(join(out,'settings.json'),JSON.stringify({hot,cold,wire,unexpectedRequests:bad,limits:'Controlled pi-ai openai-completions model; host settings only. An explicit one-shot temperature is not a saved chat default. No Qt controls or vendor endpoint.'},null,2)+'\n',{mode:0o600});}
  }finally{server.stop(true);await rm(root,{recursive:true,force:true});}
},35000);
