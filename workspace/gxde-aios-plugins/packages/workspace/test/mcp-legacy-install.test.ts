import {expect,test} from 'bun:test';
import {execFile} from 'node:child_process';
import {mkdtemp,mkdir,readlink,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';

// No fallback to an unconfined socket bus, package manager or Host when namespaces are unavailable.
test.skipIf(process.platform!=='linux')('F116/F117: DSH installs a local example; an approved legacy SSE tool result reaches the requesting model',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-mcp-install-'));
  try{
    const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url));
    const script=fileURLToPath(new URL('./mcp-legacy-install-host.mjs',import.meta.url));
    const env={PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
      XDG_STATE_HOME:join(home,'state'),CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',
      DBUS_SESSION_BUS_ADDRESS:'unix:abstract=gxde-mcp-private',DBUS_SYSTEM_BUS_ADDRESS:'unix:abstract=gxde-mcp-no-system-bus',
      GXDE_OUTER_NET:await readlink('/proc/self/ns/net'),GXDE_OUTER_PID:await readlink('/proc/self/ns/pid')};
    let stdout:string;
    try{({stdout}=await promisify(execFile)('/usr/bin/unshare',['--user','--map-root-user','--net','--pid','--fork','--kill-child=KILL','--mount-proc','--',
      '/bin/sh','-ec','/usr/bin/ip link set lo up; /usr/bin/dbus-daemon --session --fork --nopidfile --address="$DBUS_SESSION_BUS_ADDRESS"; exec "$@"',
      'gxde-mcp-install',node,script],{cwd:home,env,timeout:38000,killSignal:'SIGKILL',maxBuffer:1024*1024}));}
    catch(error){const e=error as {stderr?:string; code?:number|string; signal?:string};const label=/^GXDE_MCP_FAILED ([\w-]{1,90})$/m.exec(e.stderr??'')?.[1];
      throw Error('Private MCP Host failed: '+(label??'launcher')+'; exit '+String(e.code??e.signal??'unknown')+'; private diagnostics withheld');}
    const prefix='GXDE_LEGACY_MCP ',lines=stdout.split('\n').filter(line=>line.startsWith(prefix));expect(lines).toHaveLength(1);
    const {runtime,F116,F117}=JSON.parse(lines[0]!.slice(prefix.length));
    expect(F116.endpoint).toEqual({method:'POST',pathname:'/messages',sameOrigin:true});
    expect(F116.unsupported.methods).toEqual(['GET']);expect(F116.unsupported.diagnostic).toContain('no alternate transport');
    expect(F116.cancelled.cancelSeen).toBe(true);expect(F116.cancelled.toolBodyCompleted).toBe(false);expect(F116.cancelled.terminal).toBe('aborted');
    expect(F116.afterCancel.serverCalls).toBe(1);expect(F116.connectionClosed && F116.listenerClosed).toBe(true);
    expect(F117.installation.rejected.packageRuns).toBe(0);expect(F117.installation.approved.result.packageResult.exitCode).toBe(0);
    expect(F117.tool.denied.serverCalls).toBe(0);expect(F117.tool.allowed.serverCalls).toBe(1);expect(F117.tool.allowed.replayedToModel).toBe(true);
    expect(F117.tool.allowed.returnedText).toContain('GXDE MCP text example 1.0.0.');expect(F117.removal.after.packagePresent).toBe(false);
    const w=F117.tool.withdrawn;
    expect(w.approval.outcome).toBe('cancelled');expect(w.withdrawal.cancelEventId).toBe(w.withdrawal.eventId);
    expect(w.withdrawal.lateReplyAcknowledged).toBe(true);expect(w.withdrawal.pendingAfter).toBe(0);
    expect(w.withdrawal.wirePosts).toBe(0);expect(w.serverCalls).toBe(0);expect(w.terminal).toBe('completed');
    expect(F117.removal.result.packageResult.exitCode).toBe(0);expect(runtime.blockedOperations).toBe(0);
    const target=process.env.GXDE_MCP_CLOSURE_EVIDENCE_DIR;if(target){const dir=resolve(target);await mkdir(dir,{recursive:true,mode:0o700});
      for(const [feature,observed] of Object.entries({F116,F117}))await writeFile(join(dir,feature+'.json'),JSON.stringify({feature,runtime,observed},null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},43000);
