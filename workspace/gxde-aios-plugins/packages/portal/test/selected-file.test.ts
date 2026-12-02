import { expect, test } from 'bun:test';
import { createHash } from 'node:crypto';
import { fileLabel, fileReferenceText, inlineTextByteLimit, isInlineTextMime, selectedFileText } from '../src/selected-file.js';
import { mediaTypeFor } from '../src/factory.js';
import type { StagedItem } from '../src/types.js';

const encoder = new TextEncoder();
const allowedMimes: readonly string[] = [
  'text/plain', 'text/markdown', 'text/html', 'text/csv', 'text/x-source',
  'application/json', 'application/xml', 'application/x-yaml', 'application/javascript',
];
const excludedMimes: readonly string[] = [
  '', 'text', 'Text/plain', ' text/plain', 'application/JSON', 'application/json; charset=utf-8',
  'application/ld+json', 'application/xhtml+xml', 'application/yaml', 'application/x-javascript',
  'application/octet-stream', 'application/pdf', 'image/svg+xml', 'image/png', 'audio/mpeg', 'video/mp4',
];

test('only legacy text MIME types can inline an otherwise valid UTF-8 body', () => {
  const body = 'plain UTF-8 文本';
  const bytes = encoder.encode(body);
  for (const mime of allowedMimes) {
    expect(isInlineTextMime(mime)).toBe(true);
    expect(selectedFileText('document', mime, bytes)).toBe(`【附件】document\n${body}`);
  }
  for (const mime of excludedMimes) {
    expect(isInlineTextMime(mime)).toBe(false);
    expect(selectedFileText('document.txt', mime, bytes)).toBeUndefined();
  }
});

test('missing picker MIME uses known text extensions, never guesses text from arbitrary bytes', () => {
  expect(mediaTypeFor('meeting.ics')).toBe('text/calendar');
  expect(mediaTypeFor('rules.yaml')).toBe('application/x-yaml');
  expect(mediaTypeFor('unknown.gxde-f018',encoder.encode('readable but unclassified'))).toBe('application/octet-stream');
});

test('the inline limit is exactly 512 KiB, inclusive, rather than a character limit', () => {
  expect(inlineTextByteLimit).toBe(512 * 1024);
  const body = 'a'.repeat(512 * 1024);
  expect(selectedFileText('boundary.txt', 'text/plain', encoder.encode(body)))
    .toBe(`【附件】boundary.txt\n${body}`);
  expect(selectedFileText('boundary.txt', 'text/plain', encoder.encode(body + 'a'))).toBeUndefined();
});

test('multibyte UTF-8 accepts exactly 512 KiB and rejects one byte over', () => {
  const body = '界'.repeat(Math.floor((512 * 1024) / 3)) + 'é';
  const bytes = encoder.encode(body);
  expect(bytes.byteLength).toBe(512 * 1024);
  expect(selectedFileText('多字节.txt', 'text/plain', bytes)).toBe(`【附件】多字节.txt\n${body}`);
  expect(selectedFileText('多字节.txt', 'text/plain', encoder.encode(body + 'a'))).toBeUndefined();
});

test('ordinary whitespace, CRLF, Unicode and empty bodies remain exact', () => {
  const bodies: readonly string[] = ['', ' \t\r\n  first\r\n中文 e\u0301 \t\r\n \n', '\ufffd\u2028line\u2029end'];
  for (const body of bodies) {
    expect(selectedFileText('body.txt', 'text/plain', encoder.encode(body))).toBe(`【附件】body.txt\n${body}`);
  }
});

test('UTF-8 BOM is preserved as content, including in the byte budget', () => {
  const body = '\ufeff \r\ntext\ufeff tail\r\n';
  expect(selectedFileText('bom.txt', 'text/plain', encoder.encode(body))).toBe(`【附件】bom.txt\n${body}`);
  const boundary = '\ufeff' + 'a'.repeat(512 * 1024 - 3);
  expect(selectedFileText('bom.txt', 'text/plain', encoder.encode(boundary))).toBe(`【附件】bom.txt\n${boundary}`);
  expect(selectedFileText('bom.txt', 'text/plain', encoder.encode(boundary + 'a'))).toBeUndefined();
});

test('malformed UTF-8 is rejected rather than replaced, without poisoning the next decode', () => {
  const malformed: readonly (readonly number[])[] = [
    [0x80], [0xc3], [0xc3, 0x28], [0xc0, 0xaf], [0xe2, 0x28, 0xa1],
    [0xed, 0xa0, 0x80], [0xf0, 0x9f, 0x92], [0xf4, 0x90, 0x80, 0x80], [0xff, 0xfe, 0x61, 0],
  ];
  for (const bytes of malformed) {
    expect(selectedFileText('invalid.txt', 'text/plain', Uint8Array.from(bytes))).toBeUndefined();
    expect(selectedFileText('valid.txt', 'text/plain', encoder.encode('valid'))).toBe('【附件】valid.txt\nvalid');
  }
});

test('NUL and non-whitespace C0/C1 controls reject even valid UTF-8', () => {
  for (let code = 0; code <= 0x9f; code++) {
    if ((code >= 0x20 && code < 0x7f) || code === 9 || code === 10 || code === 13) continue;
    const bytes = encoder.encode(`before${String.fromCharCode(code)}after`);
    expect(selectedFileText('binary.txt', 'text/plain', bytes)).toBeUndefined();
  }
});

test('binary signatures masquerading as text never become decoded prompt bodies', () => {
  const binaries: readonly Uint8Array[] = [
    Uint8Array.of(137, 80, 78, 71, 13, 10, 26, 10),
    Uint8Array.of(80, 75, 3, 4, 0, 0),
    Uint8Array.of(71, 73, 70, 56, 57, 97, 1, 0),
  ];
  for (const bytes of binaries) {
    for (const mime of allowedMimes) expect(selectedFileText('disguised.txt', mime, bytes)).toBeUndefined();
  }
});

test('decodes only the supplied byte view, not surrounding buffer contents', () => {
  const storage = Uint8Array.of(0, 0xff, 0x68, 0x69, 0);
  expect(selectedFileText('slice.txt', 'text/plain', storage.subarray(2, 4))).toBe('【附件】slice.txt\nhi');
  expect(storage).toEqual(Uint8Array.of(0, 0xff, 0x68, 0x69, 0));
});

test('display labels strip Unix, Windows and mixed path prefixes and unsafe controls', () => {
  const cases: readonly (readonly [string, string])[] = [
    ['/generated/private/report.txt', 'report.txt'],
    ['C:\\generated\\private\\report.txt', 'report.txt'],
    ['C:report.txt', 'report.txt'],
    ['C:\\generated/private\\report.txt', 'report.txt'],
    ['../../private/report.txt', 'report.txt'],
    ['\\\\host\\share\\report.txt', 'report.txt'],
    ['  report.txt  ', 'report.txt'],
    ['report\r\nMIME: fake\t\u0085\u2028\u2029.txt', 'reportMIME: fake.txt'],
    ['\u2066safe\u202etxt.exe\u2069', 'safetxt.exe'],
    ['nul\u0000escape\u001bdelete\u007f.txt', 'nulescapedelete.txt'],
  ];
  for (const [name, label] of cases) {
    expect(fileLabel(name)).toBe(label);
    expect(selectedFileText(name, 'text/plain', encoder.encode('body'))).toBe(`【附件】${label}\nbody`);
  }
});

test('missing display leaves cannot disclose a parent directory or create an empty header', () => {
  for (const name of ['', '.', '..', '/generated/private/', 'C:\\private\\', '\u0000\r\n\u202e']) {
    const label = fileLabel(name);
    expect(label).toMatch(/^[^/\\\p{Cc}\p{Cf}\p{Zl}\p{Zp}]+$/u);
    expect(['.', '..']).not.toContain(label);
    expect(label).not.toContain('private');
  }
});

test('file references carry full CAS identity and metadata, never contents or acquisition paths', () => {
  const bytes = encoder.encode('GENERATED_PAYLOAD_NOT_FOR_PROVIDER\u0000\u0001');
  const sha256 = createHash('sha256').update(bytes).digest('hex');
  const item: StagedItem = {
    id: 'b6b1b46e-3dd0-4412-af72-6f1a3eb652f2', kind: 'file',
    name: 'C:\\generated\\private\\report.bin', mediaType: 'application/octet-stream',
    blob: { sha256, byteLength: bytes.byteLength },
    pinned: false, checked: true, createdAt: 1, updatedAt: 1,
    sourcePath: '/generated/private/acquisition/report.bin',
    legacy: { stagingPath: '/generated/private/legacy', id: 'legacy-file' },
  };
  const reference = fileReferenceText(item);
  expect(reference).toContain('【附件引用】report.bin');
  expect(reference).toContain(`portal:${item.id}:sha256:${sha256}`);
  expect(reference).toContain(`Size: ${bytes.byteLength} bytes`);
  expect(reference).toContain('MIME: application/octet-stream');
  expect(reference).toContain('Reference only');
  expect(reference).toContain('file contents have not been provided');
  expect(reference).toContain('provider cannot read this local Portal reference');
  expect(reference).not.toContain('private');
  expect(reference).not.toContain('GENERATED_PAYLOAD_NOT_FOR_PROVIDER');
  expect(reference).not.toContain(Buffer.from(bytes).toString('base64'));
  expect(reference).not.toMatch(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f]/u);
  const relocated: StagedItem = { ...item, name: '/another/generated/report.bin', sourcePath: '/another/source' };
  expect(fileReferenceText(relocated)).toBe(reference);
  expect(fileReferenceText({ ...item, id: 'b14229e8-4412-49ee-b5a4-e621f38d5c1b' })).not.toBe(reference);
  const otherBlob = { sha256: createHash('sha256').update('other generated bytes').digest('hex'), byteLength: 21 };
  expect(fileReferenceText({ ...item, blob: otherBlob })).toContain(`portal:${item.id}:sha256:${otherBlob.sha256}`);
});

test('untrusted filenames remain single-line labels rather than shell or tool instructions', () => {
  const item: Pick<StagedItem, 'name' | 'mediaType' | 'blob' | 'id'> = {
    id: '93059897-3c65-4652-8c1e-103eb0649e91',
    name: '/generated/private/report\r\n$(touch injected); \u2028MIME: forged.bin',
    mediaType: 'application/octet-stream',
    blob: { sha256: createHash('sha256').update('').digest('hex'), byteLength: 0 },
  };
  const reference = fileReferenceText(item);
  const lines = reference.split('\n');
  expect(lines[0]).toBe('【附件引用】report$(touch injected); MIME: forged.bin');
  expect(lines.filter((line) => line.startsWith('MIME:'))).toEqual(['MIME: application/octet-stream']);
  expect(lines.slice(1).join('\n')).not.toContain('touch injected');
  expect(reference).not.toContain('private');
  expect(reference).toContain('Size: 0 bytes');
});
