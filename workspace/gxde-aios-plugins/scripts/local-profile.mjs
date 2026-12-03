import { fileURLToPath, pathToFileURL } from 'node:url';
import { accessSync } from 'node:fs';
import { loadOverlayPatches } from '@deepseek-ai/dsh-app-boot';
import { installedRuntime, managedBrowserConfig, runtimeModule } from './runtime-manifest.mjs';

const localPath = (pkg, runtime) => {
  if (runtime) return runtimeModule(runtime, pkg);
  const path=fileURLToPath(import.meta.resolve(pkg)); accessSync(path); return path;
};
const entry = (id, pkg=id, options={}, runtime=null) => ({id,name:localPath(pkg, runtime),...options});

/** Read the package-owned bundle; resolve inserted rows for this local installation. */
function bundleLayer(pkg, runtime) {
  const layer = loadOverlayPatches('dsh', localPath(pkg + '/cordis.patch.yml', runtime));
  for (const patch of layer) for (const row of patch.insert ?? []) row.name = localPath(row.name, runtime);
  return layer;
}
export function localWorkspaceLayer() {
  return bundleLayer('gxde-plugin-workspace', installedRuntime());
}
/** Explicit opt-in read-approval layer for callers that request the existing adapter. */
export function desktopWorkspaceLayer() {
  const runtime = installedRuntime();
  return [...bundleLayer('gxde-plugin-workspace', runtime),
    {insert:[entry('gxde-workspace-read-approval', 'gxde-plugin-workspace/read-approval', {}, runtime)]}];
}
/** Desktop overlay; native DSH owns models, credentials, sessions and authorization. */
export function localProfile({ browserUse = false } = {}) {
  const runtime = installedRuntime();
  const browserConfig = browserUse && runtime ? managedBrowserConfig(runtime) : { mode: 'launch', headless: true };
  return [
    ...bundleLayer('gxde-plugin-workspace', runtime),
    ...bundleLayer('gxde-plugin-portal', runtime),
    ...bundleLayer('gxde-plugin-todo', runtime),
    ...bundleLayer('gxde-plugin-balance', runtime),
    { insert: [
      entry('dsh-go-bridge', 'dsh-go-bridge', {}, runtime),
      ...(browserUse ? [
        entry('browser-use', '@deepseek-ai/dsh-browser-use', {}, runtime),
        entry('experimental-browser-use-playwright-mcp', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
          { config: browserConfig }, runtime),
      ] : []),
    ] },
  ];
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  process.stdout.write(JSON.stringify(localProfile(),null,2)+'\n');
}
