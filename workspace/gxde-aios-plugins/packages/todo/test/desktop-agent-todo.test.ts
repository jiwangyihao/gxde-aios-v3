import { test, expect } from 'bun:test';
import { execFile } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

// Linux shipping surface. No inherited HOME, credentials, display, accessibility session or desktop bus.
test('F104: real agent todo updates do not alter the same private desktop user list', async () => {
  const driver=fileURLToPath(new URL('./desktop-agent-todo.py',import.meta.url));
  const run=promisify(execFile);
  let stdout:string;
  try { ({stdout}=await run('/usr/bin/python3',['-I','-B',driver],{env:{PATH:'/usr/bin:/bin',LANG:'C.UTF-8'},timeout:70000})); }
  catch(error){const marker=/^GXDE_TODO_CHECK_FAILED ([a-zA-Z0-9_-]{1,96})$/m.exec((error as {stderr?:string}).stderr ?? '');
    throw new Error('Private Qt/DSH todo check failed: '+(marker?.[1] ?? 'launcher')+'; no personal-display fallback');}
  const prefix='GXDE_TODO_ISOLATION '; const lines=stdout.trim().split('\n');
  expect(lines.length===1 && lines[0]!.startsWith(prefix)).toBe(true);
  const report=JSON.parse(lines[0]!.slice(prefix.length));
  expect(report.sharedProfile).toEqual({home:true,dshHome:true,xdgDataHome:true,networkNamespace:true});
  expect(report.before).toEqual([{text:'User: file the receipt',done:true},{text:'User: review the outline',done:false}]);
  expect(report.checks.write.userRows).toEqual(report.before); expect(report.checks.update.userRows).toEqual(report.before);
  expect(report.cold).toEqual(report.before); expect(report.stableDesktopIds).toBe(true);
  expect(report.agent).toEqual({tool:'todo_write',projection:'todos',todoWrites:2,modelRequests:0,blocked:0,persistedReadback:true});
  expect(report).toMatchObject({desktopProcessCount:2,desktopIpConnectionAttempts:0,automaticMirrorObserved:false});
  if(process.env.GXDE_TASK_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_TASK_EVIDENCE_DIR);await mkdir(dir,{mode:0o700,recursive:true});
    await writeFile(join(dir,'isolation.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
},75000);
