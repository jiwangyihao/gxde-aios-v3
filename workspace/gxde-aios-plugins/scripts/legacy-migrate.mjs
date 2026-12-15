#!/usr/bin/env node
import { parseArgs } from 'node:util';
import { Context } from '@deepseek-ai/cordis';
import { localInputPath } from '@gxde-aios/plugin-kit/local-input';

const usage = [
  'gxde-legacy-migrate staging import <staging.json> (--global | --workspace <id>) [--session <id>] [--resource-dir <dir>]...',
  'gxde-legacy-migrate staging list (--global | --workspace <id>) [--session <id>]',
  'gxde-legacy-migrate todo import <todo.json> (--global | --workspace <id>)',
  'gxde-legacy-migrate todo list (--global | --workspace <id>)',
  'gxde-legacy-migrate profile import <profiles.json>',
  '  {"profiles":[{"name":"reader","sandbox":"read-only"},{"name":"writer","sandbox":"workspace-write"}]}',
  '  Creates new DSH headless profiles. Omit sandbox or use false to keep the deployment default.',
  '  Container, network and other non-equivalent requirements are not downgraded. Existing profiles are untouched.',
  'Targets are on the current local host. No resource directory is implicitly approved. Stop its writer first.',
  'Exit: 0 complete/list, 1 failed, 2 usage, 3 partial staging or profile import (see skipped).',
].join('\n');
class UsageError extends Error {}
/** @param {string | undefined} value */
function validId(value) {return typeof value==='string' && value.length<=1024 && value.trim()===value && value.length>0 && !/[\u0000-\u001f\u007f]/u.test(value);}
/** @param {string[]} args */
async function run(args) {
  const {positionals, values, tokens}=parseArgs({args,strict:true,allowPositionals:true,tokens:true,
    options:{global:{type:'boolean'},workspace:{type:'string'},session:{type:'string'},'resource-dir':{type:'string',multiple:true}}});
  const [kind,action,input]=positionals;
  if (kind === 'profile') {
    if (action !== 'import' || positionals.length !== 3 || Object.keys(values).length)
      throw new UsageError('Use profile import with one local JSON index and no scope overrides');
    const { importProfiles } = await import('./profile-migration.mjs');
    return importProfiles(input);
  }
  if((kind!=='staging' && kind!=='todo') || (action!=='import' && action!=='list') || positionals.length!==(action==='import'?3:2)) throw new UsageError('Select one migration and one operation');
  const seen=new Set();
  for(const token of tokens) if(token.kind==='option' && token.name!=='resource-dir') {
    if(seen.has(token.name))throw new UsageError('Repeated option: --'+token.name);seen.add(token.name);
  }
  if(Boolean(values.global)===(values.workspace!==undefined) || (values.workspace!==undefined&&!validId(values.workspace))) throw new UsageError('Select exactly one target: --global or --workspace <id>');
  if(values.session!==undefined && (kind!=='staging'||values.workspace===undefined||!validId(values.session))) throw new UsageError('Only workspace staging accepts --session <id>');
  if(values['resource-dir'] && (kind!=='staging'||action!=='import')) throw new UsageError('--resource-dir applies only to staging import');
  const source=action==='import'?localInputPath(input):undefined;
  const resourceDirs=(values['resource-dir']??[]).map(localInputPath);
  const workspaceId=values.workspace??null;
  // Runtime-selected module: a todo operation never mounts Portal (or vice versa).
  const entry=kind==='todo'?'gxde-plugin-todo':'gxde-plugin-portal';
  const plugin=await import(entry);
  const ctx=new Context();
  try {
    await ctx.plugin(plugin,{});
    if(kind==='todo'){
      const service=ctx.get('gxdeTodo');if(!service)throw new Error('Local user todo service is unavailable');
      const scope={hostId:service.hostId,workspaceId,sessionId:null};
      if(source===undefined)return {kind,action,status:'listed',scope,namespace:'user',items:service.listUsers(scope)};
      const {imported,skipped}=await service.importLegacy(scope,source);
      return {kind,action,status:!imported.length && skipped.length?'retained':'complete',scope,namespace:'user',
        imported:imported.length,importedItems:imported,skipped:skipped.map(({id})=>({id,reason:'identity-already-imported'}))};
    }
    const service=ctx.get('gxdePortal');if(!service)throw new Error('Local staging service is unavailable');
    const scope={hostId:service.hostId,workspaceId,sessionId:values.session??null};
    const before=service.snapshot(scope);
    if(source===undefined)return {kind,action,status:'listed',...before};
    const report=await service.importSeeStaging(scope,source,before.revision,{resourceDirs});
    const existing=new Set(before.items.map(item=>item.id));
    const importedItems=report.snapshot.items.filter(item=>!existing.has(item.id)).map(item=>({id:item.id,legacyId:item.legacy?.id,kind:item.kind,name:item.name}));
    return {kind,action,status:report.skipped.length?'partial':report.alreadyImported?'retained':'complete',scope,
      sourceSha256:report.sourceSha256,revision:report.snapshot.revision,alreadyImported:report.alreadyImported,
      imported:report.imported,importedItems,deduplicated:report.deduplicated,
      // The index row is identifiable without printing a rejected URL's userinfo or query string.
      skipped:report.skipped.map(({index,id,name,reason})=>({index,id,...(name?{name}:{}),reason}))};
  } finally {await ctx.fiber.dispose();}
}
const args=process.argv.slice(2);
if(args.length===1 && (args[0]==='--help'||args[0]==='-h'))console.log(usage);
else try {
  const result=await run(args);
  console.log(JSON.stringify(result));
  if(result.status==='partial')process.exitCode=3;
} catch(error) {
  const code=error instanceof Error && 'code' in error?String(error.code):undefined;
  const badArgs=error instanceof UsageError || code?.startsWith('ERR_PARSE_ARGS_');
  const message=error instanceof SyntaxError?'Invalid JSON; migration was not completed.':error instanceof Error?error.message:'Migration failed';
  console.error(JSON.stringify({status:'failed',...(code?{code}:{}),message}));
  if(badArgs)console.error(usage);
  process.exitCode=badArgs?2:1;
}
