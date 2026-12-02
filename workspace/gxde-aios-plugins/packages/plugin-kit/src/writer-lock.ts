/** A native SQLite exclusive transaction is only a process-lifetime file lock.
 * Never unlink the anchor: the existing JSON indexes remain the sole business stores. */
interface LockDatabase { exec(sql:string):unknown; close():void }
// Runtime-selected: Node cannot import bun:sqlite and Bun 1.3 uses its own SQLite implementation.
const runtime:string=process.versions.bun?'bun:sqlite':'node:sqlite';
const sqlite=await import(runtime);
const Database:new(path:string)=>LockDatabase=process.versions.bun?sqlite.Database:sqlite.DatabaseSync;
export function acquireWriterLock(file:string,busy:()=>Error):()=>void {
  let db:LockDatabase|undefined;
  try {
    db=new Database(file);
    db.exec('PRAGMA busy_timeout = 0; BEGIN EXCLUSIVE');
  } catch(error) {
    db?.close();
    if(typeof error==='object' && error!==null && (('errcode' in error && error.errcode===5) || ('code' in error && error.code==='SQLITE_BUSY'))) throw busy();
    throw error;
  }
  const owned=db;
  return ()=>owned.close();
}
