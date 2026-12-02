// Passive, short-lived server for a single private Qt replay. The login URL is never part of a receipt.
import assert from 'node:assert/strict';
import { writeFile, unlink } from 'node:fs/promises';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

let stage='reopen';
try{
  const root=await contextHome('reopen');
  const host=await startContextHost({...root,patches:[{id:'llm-pi-ai',disabled:true}]});
  const input=createInterface({input:process.stdin,crlfDelay:Infinity});
  const path=join(root.home,'queue-view-ready.json');let created=false,calls=0,tools=0;
  const offModel=host.ctx.on('llm/stream',(_request,next)=>{calls++;return next();},{prepend:true});
  const offTool=host.ctx.on('tools/result',()=>{tools++;});
  try{
    stage='serve';const launchUrl=host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl());assert.equal(new URL(launchUrl).hostname,'127.0.0.1');
    await writeFile(path,JSON.stringify({launchUrl}),{mode:0o600,flag:'wx'});created=true;process.stdout.write('READY\n');
    for await(const line of input){assert.equal(line,'quit');break;}
    assert.equal(calls,0);assert.equal(tools,0);assert.equal(host.network.blocked,0);
  }finally{input.close();await offTool();await offModel();if(created)await unlink(path);await host.close();}
}catch(e){process.stderr.write('GXDE_WRITE_VIEW_FAILED '+stage+'\n');process.exitCode=1;}
