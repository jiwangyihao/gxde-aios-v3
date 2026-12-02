// Authoritative local-static v2: workspace/contracts/mascot/{pack.schema.json,
// behavior.json}. Not DSH pack.json, not desktop v1, and not a network protocol.
export const limits = Object.freeze({
  jsonBytes: 16_384,
  imageBytes: 1_048_576,
  side: 4096,
  decodedBytes: 16_777_216,
  noticeBytes: 16_384,
  textCharacters: 2000,
  pathCharacters: 240,
  depth: 60,
  metadataChunkBytes: 1_048_576,
  metadataTotalBytes: 16_777_216,
});

export type Problem = 'missing' | 'unreadable' | 'invalid' | 'integrity' | 'path' | 'size' | 'unapproved';

export class PackError extends Error {
  constructor(readonly code: Problem, detail: string) {
    super(detail);
    this.name = 'PackError';
  }
}

export function requirePack(condition: unknown, code: Problem, detail: string): asserts condition {
  if (!condition) throw new PackError(code, detail);
}

export type Json = null | boolean | number | string | readonly Json[] | { readonly [key: string]: Json };
type ObjectValue = { [key: string]: Json };

// JSON.parse alone silently accepts duplicate keys, and replaces invalid UTF-8.
// Reject both, including escaped duplicates, before examining an asset path.
export function parseJson(bytes: Uint8Array): Json {
  let text: string;
  try {
    text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    throw new PackError('invalid', 'mascot.json must be UTF-8');
  }
  let at = 0;
  const whitespace = () => {
    while (/[\x20\t\r\n]/.test(text[at] ?? 'x')) at++;
  };
  const string = (): string => {
    const start = at++;
    while (at < text.length && text[at] !== '"') {
      if (text[at] === '\\') at++;
      at++;
    }
    requirePack(at < text.length, 'invalid', 'Unterminated JSON string');
    let value: string;
    try {
      value = JSON.parse(text.slice(start, ++at)) as string;
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      throw new PackError('invalid', 'Invalid JSON string');
    }
    requirePack(!/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(value), 'invalid', 'Unpaired JSON surrogate');
    return value;
  };
  const number = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;
  const value = (depth: number): Json => {
    requirePack(depth <= limits.depth, 'invalid', 'JSON nesting limit exceeded');
    whitespace();
    const first = text[at];
    if (first === '"') return string();
    if (first === '{' || first === '[') {
      at++;
      const closing = first === '{' ? '}' : ']';
      const object: ObjectValue = Object.create(null);
      const array: Json[] = [];
      whitespace();
      if (text[at] === closing) {
        at++;
        return first === '{' ? object : array;
      }
      while (at < text.length) {
        whitespace();
        if (first === '{') {
          requirePack(text[at] === '"', 'invalid', 'Expected JSON key');
          const key = string();
          requirePack(!Object.hasOwn(object, key), 'invalid', 'Duplicate JSON key');
          whitespace();
          requirePack(text[at++] === ':', 'invalid', 'Expected JSON colon');
          object[key] = value(depth + 1);
        } else {
          array.push(value(depth + 1));
        }
        whitespace();
        if (text[at] === closing) {
          at++;
          return first === '{' ? object : array;
        }
        requirePack(text[at++] === ',', 'invalid', 'Expected JSON comma');
      }
      throw new PackError('invalid', 'Unterminated JSON container');
    }
    for (const [token, literal] of [['true', true], ['false', false], ['null', null]] as const) {
      if (text.startsWith(token, at)) {
        at += token.length;
        return literal;
      }
    }
    number.lastIndex = at;
    const match = number.exec(text);
    requirePack(match, 'invalid', 'Expected JSON value');
    at = number.lastIndex;
    const result = Number(match[0]);
    requirePack(Number.isFinite(result), 'invalid', 'Non-finite JSON number');
    return result;
  };
  const result = value(0);
  whitespace();
  requirePack(at === text.length, 'invalid', 'Trailing JSON content');
  return result;
}

export function object(value: unknown, where: string): ObjectValue {
  requirePack(value !== null && typeof value === 'object' && !Array.isArray(value), 'invalid', `${where} must be an object`);
  return value as ObjectValue;
}

export function text(value: unknown, where: string): string {
  requirePack(typeof value === 'string' && value.trim().length > 0 && !/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(value), 'invalid', `${where} must be nonempty plain text`);
  let characters = 0;
  for (const _ of value) characters++;
  requirePack(characters <= limits.textCharacters, 'invalid', `${where} is too long`);
  return value;
}

function exactKeys(value: ObjectValue, keys: readonly string[], where: string): void {
  requirePack(Object.keys(value).every((key) => keys.includes(key)), 'invalid', `Unknown ${where} field`);
}

function citation(value: unknown, where: string): string {
  const result = text(value, where);
  requirePack(/^https:\/\/[^\s/@:?#]+(?::[0-9]+)?(?:[/?#][^\s]*)?$/.test(result), 'invalid', `${where} must be a credential-free HTTPS citation`);
  let url: URL;
  try {
    url = new URL(result);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    throw new PackError('invalid', `Invalid ${where} citation`);
  }
  requirePack(url.protocol === 'https:' && !url.username && !url.password && url.hostname.length > 0, 'invalid', `Invalid ${where} citation`);
  return result;
}

function localPath(value: unknown, extension: 'png' | 'txt'): string {
  requirePack(typeof value === 'string' && value.length <= limits.pathCharacters && /^(?:[A-Za-z0-9_-][A-Za-z0-9._-]*\/)*[A-Za-z0-9_-][A-Za-z0-9._-]*$/.test(value), 'path', 'Expected a portable local relative path');
  requirePack(value.endsWith(`.${extension}`), 'invalid', `Only lowercase .${extension} files are accepted`);
  return value;
}

export type Theme = 'light' | 'dark';

export interface AssetDeclaration {
  readonly path: string;
  readonly author: string;
  readonly source: string;
  readonly license: string;
  readonly licenseUrl?: string;
  readonly licenseFile?: string;
  readonly copyright: string;
  readonly changes: string;
}

export interface MascotManifest {
  readonly version: 2;
  readonly id: string;
  readonly name: string;
  readonly assets: Readonly<Record<Theme, AssetDeclaration>>;
}

const assetKeys = ['path', 'author', 'source', 'license', 'licenseUrl', 'licenseFile', 'copyright', 'changes'] as const;

function asset(value: unknown): AssetDeclaration {
  const raw = object(value, 'asset');
  exactKeys(raw, assetKeys, 'asset');
  requirePack(raw.licenseUrl !== undefined || raw.licenseFile !== undefined, 'invalid', 'Asset requires license evidence');
  return Object.freeze({
    path: localPath(raw.path, 'png'),
    author: text(raw.author, 'author'),
    source: citation(raw.source, 'source'),
    license: text(raw.license, 'license'),
    ...(raw.licenseUrl === undefined ? {} : { licenseUrl: citation(raw.licenseUrl, 'licenseUrl') }),
    ...(raw.licenseFile === undefined ? {} : { licenseFile: localPath(raw.licenseFile, 'txt') }),
    copyright: text(raw.copyright, 'copyright'),
    changes: text(raw.changes, 'changes'),
  });
}

export function sameCredits(a: AssetDeclaration, b: AssetDeclaration): boolean {
  return assetKeys.every((key) => key === 'path' || a[key] === b[key]);
}

export function parseManifest(bytes: Uint8Array): MascotManifest {
  const raw = object(parseJson(bytes), 'mascot.json');
  exactKeys(raw, ['version', 'id', 'name', 'assets'], 'manifest');
  requirePack(raw.version === 2, 'invalid', 'Only frozen mascot.json version 2 is supported');
  requirePack(typeof raw.id === 'string' && /^[a-z][a-z0-9.-]{0,63}$/.test(raw.id), 'invalid', 'Invalid mascot id');
  const assets = object(raw.assets, 'assets');
  exactKeys(assets, ['light', 'dark'], 'assets');
  return Object.freeze({
    version: 2,
    id: raw.id,
    name: text(raw.name, 'name'),
    assets: Object.freeze({ light: asset(assets.light), dark: asset(assets.dark) }),
  });
}
