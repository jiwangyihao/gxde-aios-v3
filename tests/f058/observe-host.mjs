// Passive observation only: the shipping Qt process is the sole prompt sender.
import {appendFileSync, readFileSync, readlinkSync, writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {join} from 'node:path';
import {startPortalHost} from '/w3/test/portal-host.mjs';

const root='/tmp/f058/receiver', out='/evidence/committed-chat.jsonl';
if(process.argv[2]!==root || process.env.XDG_CURRENT_DESKTOP!=='W5-F058' ||
   !process.env.F058_OUTER_NET || readlinkSync('/proc/self/ns/net')===process.env.F058_OUTER_NET ||
   !process.env.F058_OUTER_PID || readlinkSync('/proc/self/ns/pid')===process.env.F058_OUTER_PID) process.exit(64);
const sample=readFileSync(join(root,'..','own-text.txt'),'utf8');
const done=Promise.withResolvers();
process.stdin.once('end',done.resolve);process.stdin.once('error',done.resolve);process.stdin.resume();
process.once('SIGTERM',done.resolve);process.once('SIGINT',done.resolve);
const hash=s=>createHash('sha256').update(s).digest('hex');
const textOf=v=>typeof v==='string'?v:Array.isArray(v)?v.filter(b=>b.type==='text').map(b=>b.text).join(''):'';
let host,off;
try {
    host=await startPortalHost(root);writeFileSync(out,'',{flag:'wx',mode:0o600});
    const sid=host.ready.targetSessionId;
    off=host.ctx.on('session/event',(session,e)=>{
        if(session.id!==sid)return;
        const d=e.data;const row={sessionId:session.id,type:e.type,seq:e.seq,atMs:Date.now()};
        if(e.type==='user/message' && d.source?.kind==='user') {
            const text=textOf(d.content);row.matchesStaged=text===sample;row.sha256=hash(text);row.requestId=d.source.rpcId;
        } else if(e.type==='assistant/message') {
            const text=textOf(d.message?.content);row.matchesFixtureReply=text===host.ready.reply;row.sha256=hash(text);
            row.bytes=Buffer.byteLength(text);row.interrupted=d.interrupted===true;
            if(row.matchesFixtureReply)row.text=text; // Only export the fixture's public reply, never arbitrary history.
        } else if(e.type==='turn/end') {
            row.kind=d.reason?.kind;const code=d.reason?.error?.code;if(typeof code==='string' && /^[a-z0-9_.\/-]{1,100}$/i.test(code))row.code=code;
        } else return;
        appendFileSync(out,JSON.stringify(row)+'\n');
    });
    console.log('PORTAL_HOST_READY');await done.promise;
} catch {console.error('F058 local host failed');process.exitCode=1;}
finally {off?.();await host?.close();process.stdin.pause();}
