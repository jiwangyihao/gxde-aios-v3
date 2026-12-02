import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

const amber='gxde-f107-amber',indigo='gxde-f107-indigo',command='edition-note';
type Entry={entryId:string;moduleName:string;enabled:boolean;phase:string|null;diagnostic?:string};
type Bundle={installed:boolean;enabled:boolean;official:boolean;availability:string;version:string;source:string;rows:Entry[];
  declarations:{rowId:string;moduleName:string;entryId?:string}[]};
type Receipt={commandId:string;result:{kind:string;text:string}};
type State={packages:Record<typeof amber|typeof indigo,Bundle>;menu:{definitionId:string;name:string;description:string;input:{hint:string}}[];execution:Receipt|null};
interface Report {hostId:string;states:Record<string,State>;changes:Record<string,{changed:boolean;application:string;error?:{code:string;diagnostic?:string;incompatible?:unknown[]}}>;
  deniedInputs:Record<string,Receipt>;permissions:object;pairedCommandEvents:number;turnStarts:number;modelRequests:number;deniedOperations:number}

test('F107: local bundle ownership, same-layer command refusal, explicit enable/disable and an unexempted incompatible edition',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-extension-cmd-'));
  const prefix='GXDE_EXT_COMMAND ', script=new URL('./extension-commands-host.mjs',import.meta.url);
  const run=async(mode:string):Promise<Report>=>JSON.parse((await contextProofOutput(script,home,prefix,[mode])).slice(prefix.length));
  const absent=(s:State)=>{expect(s.menu).toEqual([]);expect(s.execution).toBeNull();};
  function owner(s:State,p:typeof amber|typeof indigo){
    const which=p===amber?'amber':'indigo', bundle=s.packages[p];
    expect(s.menu).toEqual([{name:command,definitionId:p+'/'+command,description:'Show the '+which+' edition note.',
      input:{hint:(which==='amber'?'Amber':'Indigo')+' edition; no argument needed.'}}]);
    expect(s.execution?.result).toEqual({kind:'success',text:which==='amber'?'The amber edition is a pocket notebook.':'The indigo edition is a desk notebook.'});
    expect(bundle.rows).toHaveLength(1); expect(bundle.rows[0]).toMatchObject({moduleName:p,enabled:true,phase:'active'});
    expect(bundle.declarations[0]).toMatchObject({rowId:p+'-command',moduleName:p,entryId:bundle.rows[0]!.entryId});
  }
  try {
    const live=await run('commands'); const s=live.states;
    absent(s.baseline!);
    for(const name of [amber,indigo] as const){const b=s.baseline!.packages[name];
      expect(b).toMatchObject({installed:true,official:false,enabled:false,availability:'profile',version:'1.0.0'});
      expect(b.source).toContain('$HOME/editions/'+name);}
    owner(s.amberOnly!,amber); owner(s.collision!,amber);
    expect(live.changes.indigoOn?.application).toBe('failed');
    expect(s.collision!.packages[indigo].rows[0]?.diagnostic).toContain('command "edition-note" is already registered');
    expect(s.collision!.packages[indigo].rows[0]?.phase).toBe('failed');
    expect(s.afterRelease!.packages[amber].enabled).toBe(false);
    if(live.changes.retryIndigo){absent(s.afterRelease!);expect(live.changes.retryIndigo.application).toBe('applied');}
    else owner(s.afterRelease!,indigo);
    owner(s.indigoOnly!,indigo); absent(s.allOff!);
    expect(s.allOff!.packages[indigo].enabled).toBe(false);
    for(const r of [live.deniedInputs.amber,live.deniedInputs.indigo]) expect(r?.result).toEqual({kind:'error',text:'/edition-note does not accept attachments'});
    const gate=await run('version-gate'); expect(gate.hostId).toBe(live.hostId);
    absent(gate.states.refused!); const refused=gate.changes.incompatible!;
    expect(refused).toMatchObject({changed:false,application:'failed',error:{code:'incompatible-version'}});
    expect(refused.error?.incompatible).toEqual([{name:indigo,version:'2.0.0',runtimeVersion:'0.2.2-rc.1',requirements:{'engines.dsh':'>=99.0.0'}}]);
    expect(gate.states.refused!.packages[indigo]).toMatchObject({installed:true,enabled:false,rows:[]});
    expect(gate.pairedCommandEvents).toBe(0);
    for(const r of [live,gate]){
      expect(r.permissions).toEqual({before:'workspace-write',after:'workspace-write',versionExemptions:{}});
      expect(r.modelRequests).toBe(0); expect(r.turnStarts).toBe(0); expect(r.deniedOperations).toBe(0);
    }
    if(process.env.GXDE_EXTENSION_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_EXTENSION_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'commands.json'),JSON.stringify({preparation:'Local file: dependencies via npm --offline --ignore-scripts. DSH pluginManager selects bundles; no registry installer or external code.',
        live,gate},null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},45_000);
