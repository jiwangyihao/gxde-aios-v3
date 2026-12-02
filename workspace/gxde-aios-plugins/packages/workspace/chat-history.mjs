#!/usr/bin/env node
import { dshHomePath } from '@deepseek-ai/dsh-home-paths';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { LegacyArchive } from './dist/legacy.js';

const [command,...args]=process.argv.slice(2);
const arity=new Map([['import',1],['list',0],['show',1],['restore',2],['forget',1]]);
if (arity.get(command)!==args.length || args.some(value=>!value)) {
  console.error('Usage: gxde-chat-history import <chat.json> | list | show <digest> | restore <digest> <new-file> | forget <digest>');
  process.exitCode=2;
} else {
  const [arg,destination]=args;
  const archive=new LegacyArchive(dshHomePath('gxde','legacy-chat'),resolveHostId());
  try {
    switch(command){
      case 'import': console.log(JSON.stringify(await archive.importFile(arg))); break;
      case 'show': console.log(JSON.stringify(await archive.read(arg))); break;
      case 'list': console.log(JSON.stringify(await archive.list())); break;
      case 'restore': console.log(JSON.stringify(await archive.restoreFile(arg,destination))); break;
      case 'forget': await archive.forget(arg); break;
    }
  } catch(e){
    const exists=command==='restore' && e instanceof Error && 'code' in e && e.code==='EEXIST';
    console.error(exists?'Recovery target already exists; nothing was overwritten.':e instanceof Error?e.message:String(e));
    process.exitCode=1;
  }
}
