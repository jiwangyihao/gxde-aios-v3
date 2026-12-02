import { mkdtemp, mkdir, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve, sep } from 'node:path';

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export interface Vector {
  id: string;
  manifestPatch?: Json;
  filesystem?: {
    remove?: string[];
    replace?: Record<string, string>;
    outside?: Record<string, string>;
    symlinks?: Record<string, string>;
  };
  expected: { available: boolean; reason?: string };
}
export interface Conformance {
  kind: 'synthetic-conformance-only';
  installable: false;
  baseManifest: { [key: string]: Json };
  blobs: Record<string, { encoding: 'base64' | 'utf8'; data: string }>;
  files: Record<string, string>;
  cases: Vector[];
  presentationCases: {
    id: string;
    setup: { caseId: string | null; selectedId: string | null; enabled: boolean; theme: string; rootExists?: boolean };
    steps: ({ action: string; expected: Record<string, unknown> } & Record<string, unknown>)[];
  }[];
}

// RFC 7396, as frozen by W1's conformance.json. Test data only: these files
// never go into a discovery root outside this individually cleaned sandbox.
function patch(original: Json, update: Json): Json {
  if (update === null || typeof update !== 'object' || Array.isArray(update)) return structuredClone(update);
  const result: Record<string, Json> = original !== null && typeof original === 'object' && !Array.isArray(original) ? structuredClone(original) : {};
  for (const [key, value] of Object.entries(update)) {
    if (value === null) delete result[key];
    else result[key] = patch(result[key] ?? null, value);
  }
  return result;
}

function inside(root: string, relative: string): string {
  const path = resolve(root, relative);
  if (!path.startsWith(root + sep)) throw new Error(`Fixture path escapes its sandbox: ${relative}`);
  return path;
}

export async function fixture(): Promise<Conformance> {
  return JSON.parse(await readFile(new URL('../../../../contracts/mascot/conformance.json', import.meta.url), 'utf8')) as Conformance;
}

export interface MaterializedPack {
  sandbox: string;
  directory: string;
  manifest: Json;
  cleanup(): Promise<void>;
}

export async function materialize(conformance: Conformance, vector: Vector): Promise<MaterializedPack> {
  const sandbox = await mkdtemp(join(tmpdir(), 'gxde-mascot-conformance-'));
  const directory = join(sandbox, 'pack');
  await mkdir(directory);
  const manifest = vector.manifestPatch === undefined ? structuredClone(conformance.baseManifest) : patch(conformance.baseManifest, vector.manifestPatch);
  const blob = (key: string): Buffer => {
    const entry = conformance.blobs[key];
    if (!entry) throw new Error(`Missing conformance blob ${key}`);
    return Buffer.from(entry.data, entry.encoding);
  };
  const put = async (path: string, key: string) => {
    await mkdir(dirname(path), { recursive: true });
    await writeFile(path, blob(key));
  };
  try {
    for (const [path, key] of Object.entries(conformance.files)) await put(inside(directory, path), key);
    await writeFile(join(directory, 'mascot.json'), JSON.stringify(manifest));
    for (const path of vector.filesystem?.remove ?? []) await rm(inside(directory, path), { force: true, recursive: true });
    for (const [path, key] of Object.entries(vector.filesystem?.replace ?? {})) await put(inside(directory, path), key);
    for (const [path, key] of Object.entries(vector.filesystem?.outside ?? {})) await put(inside(sandbox, path), key);
    for (const [path, target] of Object.entries(vector.filesystem?.symlinks ?? {})) {
      const link = inside(directory, path);
      await rm(link, { force: true, recursive: true });
      const destination = resolve(dirname(link), target);
      if (!destination.startsWith(sandbox + sep)) throw new Error('Fixture symlink leaves the test sandbox');
      await mkdir(dirname(link), { recursive: true });
      await symlink(target, link);
    }
    return { sandbox, directory, manifest, cleanup: () => rm(sandbox, { force: true, recursive: true }) };
  } catch (error) {
    await rm(sandbox, { force: true, recursive: true });
    throw error;
  }
}
