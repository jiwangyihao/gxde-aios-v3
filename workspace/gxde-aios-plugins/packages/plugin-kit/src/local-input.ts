import { constants } from 'node:fs';
import type { BigIntStats } from 'node:fs';
import { lstat, open, realpath } from 'node:fs/promises';
import type { FileHandle } from 'node:fs/promises';
import { basename, dirname, extname, isAbsolute, join, parse, relative, resolve, sep } from 'node:path';

/** Reject URL/device/network spellings before path resolution, realpath, stat or open. */
export function localInputPath(value:string):string {
  if (typeof value!=='string' || !value.trim() || /[\u0000-\u001f\u007f]/u.test(value)) throw new TypeError('Select a local filesystem path');
  const slash=value.replaceAll('\\','/');
  const drive=process.platform==='win32' && /^[a-z]:\//i.test(slash);
  if (slash.startsWith('//') || /^\/(?:\?\?|GLOBAL\?\?|Device|GLOBALROOT|DosDevices)(?:\/|$)/i.test(slash) ||
      (/^[a-z][a-z0-9+.-]*:/i.test(slash) && !drive)) throw new TypeError('URLs, network paths and device namespaces are not local migration inputs');
  if (process.platform==='win32') {
    const tail=drive?slash.slice(3):slash;
    const alias=tail.split('/').some(p=>p!=='.' && p!=='..' && (/[. ]$/u.test(p) || /^(?:con(?:in\$|out\$)?|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/iu.test(p)));
    if (tail.includes(':') || alias) throw new TypeError('Windows devices, ambiguous names and alternate streams are not migration inputs');
  }
  return resolve(value);
}
const fileFlags = constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0);
const dirFlags = fileFlags | (constants.O_DIRECTORY ?? 0);
type InputCode = 'symlink-source' | 'hardlinked-source' | 'not-regular-file' | 'source-changed' | 'unsafe-path' | 'limit';
class InputError extends Error { constructor(readonly code: InputCode, message: string) { super(message); } }
export interface LocalDirectory { readonly path: string; readonly dev: bigint; readonly ino: bigint }
interface ReadOptions { readonly signal?: AbortSignal; readonly root?: LocalDirectory }
const same = (a: Pick<BigIntStats,'dev'|'ino'>, b: Pick<BigIntStats,'dev'|'ino'>) => a.dev === b.dev && a.ino === b.ino;
const contains = (root: string, path: string) => { const r = relative(root,path); return r !== '..' && !r.startsWith('..'+sep) && !isAbsolute(r); };
function changed(): never { throw new InputError('source-changed','Selected file or directory changed'); }
function directory(st:BigIntStats) {
  if(st.isSymbolicLink()) throw new InputError('symlink-source','Directory symlinks are not migration authority');
  if(!st.isDirectory() || st.ino<=0n) throw new InputError('unsafe-path','Cannot verify a local directory');
}
function regular(st:BigIntStats) {
  if(st.isSymbolicLink()) throw new InputError('symlink-source','File symlinks are not migration authority');
  if(!st.isFile() || st.ino<=0n) throw new InputError('not-regular-file','Select a readable regular file');
  if(st.nlink!==1n) throw new InputError('hardlinked-source','Hard-linked inputs are not accepted');
}
function unchanged(before:BigIntStats,after:BigIntStats) {
  regular(after);
  if(!same(before,after) || before.size!==after.size || before.mtimeNs!==after.mtimeNs || before.ctimeNs!==after.ctimeNs) changed();
}

/** Traverse only the exact named components. Never enumerate a resource directory. */
async function withDirectory<T>(path:string, options:ReadOptions,
  use:(anchor:string,identity:BigIntStats,prove:()=>Promise<void>)=>Promise<T>):Promise<T> {
  const {root:grant,signal}=options;
  if(grant && !contains(grant.path,path)) throw new InputError('unsafe-path','Path outside the approved resource directory');
  signal?.throwIfAborted();
  const fsRoot=parse(path).root, pieces=relative(fsRoot,path).split(sep).filter(Boolean);
  const checkGrant=(name:string,st:BigIntStats)=>{if(grant && relative(grant.path,name)==='' && !same(grant,st)) changed();};
  if(process.platform==='linux') {
    // An intermediate name can change after lstat; O_NOFOLLOW on each open relative to a pinned
    // directory FD prevents that change from redirecting a later open through a symlink.
    const handles:FileHandle[]=[await open(fsRoot,dirFlags)];
    try {
      let current=fsRoot, handle=handles[0], identity=await handle.stat({bigint:true}), grantAnchor:string|undefined;
      for(const part of pieces){
        signal?.throwIfAborted();const child=join('/proc/self/fd/'+handle.fd,part);
        const observed=await lstat(child,{bigint:true});directory(observed);
        handle=await open(child,dirFlags);handles.push(handle);current=join(current,part);
        identity=await handle.stat({bigint:true});directory(identity);if(!same(observed,identity)) changed();
        checkGrant(current,identity);if(grant && current===grant.path) grantAnchor='/proc/self/fd/'+handle.fd;
      }
      const anchor='/proc/self/fd/'+handle.fd;
      const prove=async()=>{signal?.throwIfAborted();if(await realpath(anchor)!==path || (grantAnchor && await realpath(grantAnchor)!==grant!.path)) changed();};
      await prove();return await use(anchor,identity,prove);
    } finally {for(const h of handles.reverse()) await h.close();}
  }
  // Without procfs require stable directory and file identities before any byte is read and again
  // before returning it. There is no path-only retry after a failed containment/identity check.
  let current=fsRoot, identity=await lstat(current,{bigint:true});const chain=new Map([[current,identity]]);
  for(const part of pieces){current=join(current,part);identity=await lstat(current,{bigint:true});directory(identity);checkGrant(current,identity);chain.set(current,identity);}
  const prove=async()=>{signal?.throwIfAborted();for(const [name,old] of chain){const now=await lstat(name,{bigint:true});directory(now);if(!same(old,now)) changed();}};
  await prove();return use(path,identity,prove);
}

export async function bindLocalDirectory(value:string):Promise<LocalDirectory> {
  const path=localInputPath(value);
  if(parse(path).root===path || [process.env.HOME,process.env.USERPROFILE,process.env.DSH_HOME,process.env.DSH_AGENTS_HOME].some(home=>home && contains(path,resolve(home)))) {
    throw new InputError('unsafe-path','Select a specific legacy resource directory, not a filesystem or home root');
  }
  return withDirectory(path,{},async(_anchor,st)=>Object.freeze({path,dev:st.dev,ino:st.ino}));
}

/** The caller must explicitly select the input or supply a grant for an already preflighted local member. */
export async function readLocalRegularFile(value:string,limit:number,options:ReadOptions={}):Promise<Buffer> {
  const path=localInputPath(value),name=basename(path);
  if(!Number.isSafeInteger(limit)||limit<=0) throw new RangeError('Invalid input byte limit');
  return withDirectory(dirname(path),options,async(anchor,_st,prove)=>{
    const file=join(anchor,name),prior=await lstat(file,{bigint:true});regular(prior);
    if(prior.size>BigInt(limit)) throw new InputError('limit','Selected file exceeds its byte limit');
    const handle=await open(file,fileFlags);
    try {
      unchanged(prior,await handle.stat({bigint:true}));await prove();
      const bytes=Buffer.allocUnsafe(Number(prior.size));let offset=0;
      while(offset<bytes.length){
        options.signal?.throwIfAborted();const {bytesRead}=await handle.read(bytes,offset,Math.min(65536,bytes.length-offset),offset);
        if(!bytesRead) changed();offset+=bytesRead;
      }
      unchanged(prior,await handle.stat({bigint:true}));unchanged(prior,await lstat(file,{bigint:true}));await prove();
      return bytes;
    } finally {await handle.close();}
  });
}

/** Index selection does not implicitly authorize any resource paths contained in the JSON. */
export async function readSelectedIndex(value:string,maxBytes:number):Promise<Buffer> {
  const file=localInputPath(value),name=basename(file);
  const sensitive=file.split(sep).some(part=>/^(?:\.ssh|\.gnupg|\.aws|\.azure|\.kube|\.docker|\.git|keyrings)$/i.test(part));
  if(sensitive || extname(name).toLowerCase()!=='.json' || name.startsWith('.') || /^(?:accounts?|auth|config|credentials?|secrets?|settings|tokens?)(?:[._-]|$)/i.test(name)) {
    throw new TypeError('Select a legacy JSON index, not configuration or credentials');
  }
  return readLocalRegularFile(file,maxBytes);
}
