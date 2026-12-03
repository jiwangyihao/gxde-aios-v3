import { fileURLToPath, pathToFileURL } from 'node:url';
import { accessSync } from 'node:fs';
import { loadOverlayPatches } from '@deepseek-ai/dsh-app-boot';

const localPath = pkg => {
  const path=fileURLToPath(import.meta.resolve(pkg)); accessSync(path); return path;
};
const entry = (id, pkg=id, options={}) => ({id,name:localPath(pkg),...options});

/** Read the package-owned bundle; resolve inserted rows for this local installation. */
function bundleLayer(pkg) {
  const layer = loadOverlayPatches('dsh', localPath(pkg + '/cordis.patch.yml'));
  for (const patch of layer) for (const row of patch.insert ?? []) row.name = localPath(row.name);
  return layer;
}
export function localWorkspaceLayer() {
  return bundleLayer('gxde-plugin-workspace');
}
/** Explicit opt-in read-approval layer for callers that request the existing adapter. */
export function desktopWorkspaceLayer() {
  return [...localWorkspaceLayer(), {insert:[entry('gxde-workspace-read-approval', 'gxde-plugin-workspace/read-approval')]}];
}
/** Desktop overlay; native DSH owns models, credentials, sessions and authorization. */
export function localProfile({ browserUse = false } = {}) {
  return [
    ...localWorkspaceLayer(),
    ...bundleLayer('gxde-plugin-portal'),
    ...bundleLayer('gxde-plugin-todo'),
    { insert: [
      entry('dsh-go-bridge'),
      ...(browserUse ? [
        entry('browser-use', '@deepseek-ai/dsh-browser-use'),
        entry('experimental-browser-use-playwright-mcp', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
          { config: { mode: 'launch', headless: true } }),
      ] : []),
    ] },
  ];
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  process.stdout.write(JSON.stringify(localProfile(),null,2)+'\n');
}
