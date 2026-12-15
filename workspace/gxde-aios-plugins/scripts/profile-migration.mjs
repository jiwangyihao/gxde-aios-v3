import { spawnSync } from 'node:child_process';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { Context } from '@deepseek-ai/cordis';
import { initProfile, PROFILE_PATCH_FILENAME, resolveProfileDir } from '@deepseek-ai/dsh-app-boot';
import { PROFILE_TEMPLATES } from '@deepseek-ai/dsh-official-bundles';
import { readSelectedIndex } from '@gxde-aios/plugin-kit/local-input';

// A single-runner platform can report full enforcement before its first spawn.
// Run the installed DSH wrapper, not a command supplied by the input profile.
const checkWrite = `
  const fs = require('node:fs');
  if (fs.readFileSync('marker', 'utf8') !== 'initial') process.exit(2);
  try { fs.appendFileSync('marker', 'x'); process.stdout.write('writable') }
  catch (error) {
    if (!['EACCES','EPERM','EROFS'].includes(error.code)) throw error;
    process.stdout.write('denied');
  }`;

/** @param {'read-only'|'workspace-write'} mode @param {string} parent */
async function supports(mode, parent) {
  const ctx = new Context();
  const cwd = await mkdtemp(join(parent, '.gxde-isolation-'));
  try {
    await writeFile(join(cwd, 'marker'), 'initial', { flag:'wx', mode:0o600 });
    const base = createRequire(import.meta.resolve('@deepseek-ai/dsh-base'));
    const shell = process.platform === 'win32' ? 'pwsh' : 'bash';
    for (const id of ['sandbox-policy', 'permission-presets', 'fs-sandbox', shell + '-sandbox']) {
      base.resolve('@deepseek-ai/dsh-' + id);
    }
    const backend = await import(pathToFileURL(base.resolve('@deepseek-ai/dsh-sandbox-local')).href);
    await ctx.plugin(backend.default, {});
    /** @type {import('@deepseek-ai/dsh-sandbox').SandboxProvider | undefined} */
    const sandbox = ctx.get('sandbox');
    if (!sandbox) return false;
    const { argv, enforcement } = await sandbox.confine([process.execPath, '-e', checkWrite], { mode, workspaceRoot:cwd });
    if (enforcement !== 'full') return false;
    const result = spawnSync(argv[0], argv.slice(1), {
      cwd, env:{ PATH:process.env.PATH, HOME:cwd }, timeout:5000, killSignal:'SIGKILL', encoding:'utf8',
      stdio:['ignore','pipe','ignore'], maxBuffer:1024,
    });
    return result.status === 0 && result.stdout === (mode === 'read-only' ? 'denied' : 'writable');
  } catch (error) {
    if (error instanceof Error && 'code' in error && ['MODULE_NOT_FOUND', 'ERR_MODULE_NOT_FOUND', 'SANDBOX_UNAVAILABLE',
      'SANDBOX_UNSUPPORTED_POLICY', 'ERR_DLOPEN_FAILED'].includes(String(error.code))) return false;
    throw error;
  } finally {
    try { await ctx.fiber.dispose(); } finally { await rm(cwd, {recursive:true, force:true}); }
  }
}

/** Import only file-effect requirements. Container, network and custom runner policies are not equivalent.
 * @param {string} source */
export async function importProfiles(source) {
  const input = JSON.parse((await readSelectedIndex(source, 1024 * 1024)).toString('utf8'));
  if (!Array.isArray(input?.profiles)) throw new TypeError('Expected a profiles array');
  const imported = [], skipped = [], supported = new Map();
  for (const [index, profile] of input.profiles.entries()) {
    const name = profile?.name;
    if (typeof name !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(name) || name === 'node_modules' ||
        Object.hasOwn(PROFILE_TEMPLATES, name) || name === 'gxde-aios-tui') {
      skipped.push({index, reason:'invalid-or-reserved-profile'}); continue;
    }
    const mode = Object.hasOwn(profile, 'sandbox') ? profile.sandbox : false;
    if (Object.keys(profile).some(key => key !== 'name' && key !== 'sandbox') ||
        (mode !== false && mode !== 'read-only' && mode !== 'workspace-write')) {
      skipped.push({index, name, reason:'unsupported-profile-requirements'}); continue;
    }
    const dir = resolveProfileDir(name), parent = dirname(dir);
    await mkdir(parent, {recursive:true, mode:0o700});
    if (mode !== false) {
      if (!supported.has(mode)) supported.set(mode, await supports(mode, parent));
      if (!supported.get(mode)) {
        skipped.push({index, name, reason:'equivalent-sandbox-unavailable'}); continue;
      }
    }
    try { await mkdir(dir, {mode:0o700}); }
    catch (error) {
      if (!(error instanceof Error && 'code' in error && error.code === 'EEXIST')) throw error;
      skipped.push({index, name, reason:'profile-exists'}); continue;
    }
    try {
      // Publish the permission policy before initProfile makes the profile launchable.
      if (mode !== false) await writeFile(join(dir, PROFILE_PATCH_FILENAME), JSON.stringify([
        {id:'sandbox-policy', config:{mode}},
        {id:'approval', config:{policy:'ask'}},
        // Cordis replaces the whole config. Advertise only the verified preset, never a wider fallback.
        {id:'permission', config:{defaultPreset:mode, presets:{[mode]:{sandbox:mode, approval:'ask'}}}},
      ]) + '\n', {flag:'wx', mode:0o600});
      initProfile(dir, PROFILE_TEMPLATES.headless.bundles);
    } catch (error) {
      await rm(dir, {recursive:true, force:true});
      throw error;
    }
    imported.push({index, name, sandbox:mode || 'deployment-default'});
  }
  return {kind:'profile', action:'import', status:skipped.length ? 'partial' : 'complete', imported, skipped};
}
