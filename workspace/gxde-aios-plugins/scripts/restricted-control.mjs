// Local OS user management only: never exported as a DSH tool, browser RPC, or slash command.
import {createHash} from 'node:crypto';
import {constants as fs} from 'node:fs';
import {chmod, lstat, mkdir, open, realpath, unlink} from 'node:fs/promises';
import {createConnection, createServer} from 'node:net';
import {dirname, isAbsolute, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {resolveDshHome, resolveAgentsHome} from '@deepseek-ai/dsh-home-paths';

const packetLimit=128*1024, replyLimit=1024*1024, localTimeout=20000;
const uid=()=>process.getuid();
const err=(code,message)=>Object.assign(new Error(message),{code});
const ownerFailure=()=>err('F107_OWNER','A private owner-only Linux profile and management socket are required');
const usage='extension install FILE | list | enable|disable|remove ID SHA256 | grant ID SHA256 read|write|get RESOURCE TARGET | revoke ID SHA256 read|write|get RESOURCE';
function safeError(error){
  if(error && /^F107_[A-Z_]{1,48}$/.test(error.code))return {code:error.code,message:String(error.message).replace(/[\r\n]/g,' ').slice(0,384)};
  if(['ECONNREFUSED','ENOENT'].includes(error?.code))return {code:'F107_OFFLINE',message:'Start the local Host with --restricted-extensions'};
  return {code:'F107_OWNER',message:'Restricted extension management failed'};
}
async function ownedDir(path,create,privateMode=true){
  if(create){try{await mkdir(path,{mode:0o700});}catch(e){if(e.code!=='EEXIST')throw e;}}
  const info=await lstat(path);
  if(!info.isDirectory()||info.uid!==uid()||(info.mode&(privateMode?0o077:0o022)))throw ownerFailure();
  return path;
}
async function locations(create){
  if(process.platform!=='linux')throw err('F107_ISOLATION','Restricted extensions require Linux');
  const root=await realpath(resolveDshHome());await ownedDir(root,false,false);
  const state=await ownedDir(join(root,'restricted-commands-v1'),create);
  let socket=join(state,'owner.sock');
  if(Buffer.byteLength(socket)>100){
    // XDG_RUNTIME_DIR is provisioned per login, not guessed from a shared temporary path.
    const run=process.env.XDG_RUNTIME_DIR;
    if(!run || !isAbsolute(run) || await realpath(run)!==run)throw err('F107_OWNER','Use a short, canonical, owner-only XDG_RUNTIME_DIR for this profile');
    await ownedDir(run,false);
    const profile=createHash('sha256').update(state).digest('hex').slice(0,32);
    socket=join(run,'gxde-ext-'+profile+'.sock');
    if(Buffer.byteLength(socket)>100)throw err('F107_OWNER','XDG_RUNTIME_DIR is too long for a management socket');
  }
  return {root,state,socket};
}
async function checkedSocket(path){
  const s=await lstat(path);if(!s.isSocket()||s.uid!==uid()||(s.mode&0o077))throw ownerFailure();return s;
}
function receiveLine(socket,max,onFrame,onBad){
  const chunks=[];let bytes=0,done=false;
  const fail=()=>{if(!done){done=true;onBad();}};
  socket.on('data',chunk=>{
    if(done)return;
    bytes+=chunk.length;if(bytes>max)return fail();
    const i=chunk.indexOf(10);if(i<0){chunks.push(chunk);return;}if(i!==chunk.length-1)return fail();
    chunks.push(chunk.subarray(0,i));done=true;
    try{onFrame(JSON.parse(Buffer.concat(chunks,bytes-1).toString('utf8')));}catch{onBad();}
  });
  socket.on('end',fail);
}

// Resolve trusted control-plane locations once, never a package target. The agents directory need not exist yet.
async function protectedRoot(path){
  try{return await realpath(path);}catch(e){
    if(e.code!=='ENOENT')throw e;
    const parent=dirname(path);if(parent===path)throw e;
    return join(await protectedRoot(parent),path.slice(parent.length+(parent==='/'?0:1)));
  }
}

export async function attachRestrictedControl(ctx){
  const {root,state,socket:path}=await locations(true);
  const {openRestrictedManager}=await import('./restricted-manager.mjs');
  const protectedRoots=await Promise.all([root,resolveAgentsHome(),dirname(dirname(fileURLToPath(import.meta.url))),dirname(path)].map(protectedRoot));
  const manager=await openRestrictedManager(ctx,state,{protectedRoots}); // Owns the profile writer lock before stale socket removal.
  const clients=new Set();let binding,closing,closingRequested=false;
  const server=createServer(client=>{
    if(closingRequested||clients.size>=32){client.destroy();return;}
    clients.add(client);client.once('close',()=>clients.delete(client));client.on('error',()=>client.destroy());
    client.setTimeout(localTimeout,()=>client.destroy());
    const reply=value=>{if(!client.destroyed)client.end(JSON.stringify(value)+'\n');};
    receiveLine(client,packetLimit,request=>{
      if(!request||typeof request!=='object'||Array.isArray(request))return reply({ok:false,error:{code:'F107_REQUEST',message:'Expected one command object'}});
      manager.request(request).then(reply,e=>reply({ok:false,error:safeError(e)}));
    },()=>client.destroy());
  });
  const close=()=>closing??=(async()=>{
    closingRequested=true;
    const stopped=server.listening?new Promise(resolve=>server.close(resolve)):Promise.resolve();
    for(const client of clients)client.destroy();
    try{await stopped;
      if(binding){try{const s=await lstat(path);if(s.dev===binding.dev&&s.ino===binding.ino)await unlink(path);}catch(e){if(e.code!=='ENOENT')throw e;}}
    }finally{await manager.close();}
  })();
  try{
    try{await checkedSocket(path);await unlink(path);}catch(e){if(e.code!=='ENOENT')throw e;}
    await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(path,()=>{server.off('error',reject);resolve();});});
    await chmod(path,0o600);binding=await checkedSocket(path);
    server.on('error',()=>{void close().catch(()=>{});});
    ctx.effect(()=>close);
  }catch(error){await close();throw error;}
}

async function ownerRequest(request){
  const {socket:path}=await locations(false);await checkedSocket(path);
  return new Promise((resolve,reject)=>{
    const socket=createConnection(path);const fail=e=>{socket.destroy();reject(e);};
    socket.once('error',fail);socket.setTimeout(localTimeout,()=>fail(err('F107_TIMEOUT','No management reply')));
    socket.once('connect',()=>socket.write(JSON.stringify(request)+'\n'));
    receiveLine(socket,replyLimit,value=>{socket.destroy();if(!value||typeof value.ok!=='boolean')return reject(ownerFailure());resolve(value);},()=>fail(ownerFailure()));
    socket.once('close',()=>reject(ownerFailure()));
  });
}
async function cliRequest(argv){
  const [action,...args]=argv;
  const sizes={list:0,install:1,enable:2,disable:2,remove:2,grant:5,revoke:4};
  if(!Object.hasOwn(sizes,action)||args.length!==sizes[action])throw err('F107_USAGE',usage);
  if(action==='list')return {action};
  if(action==='install'){
    const file=await open(args[0],fs.O_RDONLY|fs.O_NOFOLLOW|fs.O_NONBLOCK);
    try{
      const st=await file.stat();if(!st.isFile()||!st.size||st.size>65536)throw err('F107_PACKAGE','Expected a regular JSON command package of at most 64 KiB');
      const bytes=Buffer.alloc(st.size+1);let used=0;
      while(used<bytes.length){const {bytesRead}=await file.read(bytes,used,bytes.length-used,null);if(!bytesRead)break;used+=bytesRead;}
      if(used!==st.size)throw err('F107_PACKAGE','Package changed while reading');
      return {action,package:bytes.toString('base64',0,used)};
    }finally{await file.close();}
  }
  const [id,digest,op,resource,target]=args;
  if(action==='grant'&&op!=='get'&&!isAbsolute(target))throw err('F107_USAGE','Use an absolute existing file path');
  return {action,id,digest,...(op?{op,resource}:{}),...(target?{target}:{})};
}
export async function extensionCLI(argv){
  let result;
  try{result=await ownerRequest(await cliRequest(argv));}catch(error){result={ok:false,error:safeError(error)};}
  process.stdout.write(JSON.stringify(result)+'\n');return result.ok?0:1;
}
