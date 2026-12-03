import { fileURLToPath, pathToFileURL } from 'node:url';
import { accessSync } from 'node:fs';
import { loadOverlayPatches } from '@deepseek-ai/dsh-app-boot';

const packages = ['portal','todo','account-cost','search-policy','remote-companion','desktop-control','mascot-pack'];
const localPath = pkg => {
  const path=fileURLToPath(import.meta.resolve(pkg)); accessSync(path); return path;
};
const entry = (id, pkg=id, options={}) => ({id,name:localPath(pkg),...options});

/** The workspace bundle owns its host policy. Resolve only inserted package names for the standalone overlay. */
export function localWorkspaceLayer() {
  const layer=loadOverlayPatches('dsh',localPath('gxde-plugin-workspace/cordis.patch.yml'));
  for (const patch of layer) for (const row of patch.insert ?? []) row.name=localPath(row.name);
  return layer;
}
/** The desktop profile asks before each native read, even if no answering client is connected. */
export function desktopWorkspaceLayer() {
  return [...localWorkspaceLayer(), {insert:[entry('gxde-workspace-read-approval', 'gxde-plugin-workspace/read-approval')]}];
}
/** A normal local Cordis overlay. Nothing modifies a DSH installation or starts a server here. */
export function localProfile() {
  return [...desktopWorkspaceLayer(),{id:'attachment-local',name:'@deepseek-ai/dsh-attachment-local',disabled:true},{insert:[
    entry('gxde-portal-original-attachments','gxde-plugin-portal/original-attachments'),
    entry('dsh-go-bridge'),
    // Installed, not paired or connected. Enabling the native remote host is an explicit operator choice.
    entry('ds-harness-remote','ds-harness-remote',{inject:['webServer'],config:{enabled:false,role:'host',
      codex:{enabled:false},acp:{enabled:false},terminal:{enabled:false},remoteTools:{enabled:false},loopback:{ports:[]}}}),
    ...packages.map(short=>entry('gxde-plugin-'+short)),
  ]}];
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  process.stdout.write(JSON.stringify(localProfile(),null,2)+'\n');
}
