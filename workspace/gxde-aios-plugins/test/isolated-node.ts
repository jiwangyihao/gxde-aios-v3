import { execFile } from 'node:child_process';
import { createRequire } from 'node:module';
import { delimiter, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
const run=promisify(execFile), require=createRequire(import.meta.url);
const manifest=require.resolve('node/package.json');
const binary=join(dirname(manifest),require(manifest).bin.node);
/** Use the pinned Node, a private home and an allow-list of environment variables. Never inherit provider credentials. */
export async function testNode(script:URL, home:string, args:string[]=[], capture=false) {
  try {
    const {stdout}=await run(binary,[fileURLToPath(script),...args],{cwd:home,timeout:20000,env:{
      PATH:dirname(binary)+delimiter+process.env.PATH,HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
      ...(process.env.SystemRoot?{SystemRoot:process.env.SystemRoot}:{}),
      ...(process.env.GXDE_CONTRACTS_DIR?{GXDE_CONTRACTS_DIR:resolve(process.env.GXDE_CONTRACTS_DIR)}:{}),
      ...(capture && process.env.GXDE_CAPTURE_DIR?{GXDE_CAPTURE_DIR:resolve(process.env.GXDE_CAPTURE_DIR)}:{}),
      OTEL_SDK_DISABLED:'true',CI:'true',
    }});
    return stdout;
  } catch(error) {
    const e=error as Error & {stderr?:string};
    throw new Error((e.stderr || e.message).replace(/([?&]token=)[^\s&]+/gi,'$1[redacted]'));
  }
}
