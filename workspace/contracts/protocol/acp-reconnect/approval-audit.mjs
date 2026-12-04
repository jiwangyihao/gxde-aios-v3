import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, readdir } from 'node:fs/promises';
import { join, relative } from 'node:path';

export const digest = value => createHash('sha256').update(value).digest('hex');

// Observe physical rows only. In particular, do not call a restore/repair API:
// its generated terminal rows would erase the distinction this case measures.
export async function snapshotSession(root, sessionId, cwd) {
  const directory = join(root, 'sessions');
  const files = [];
  async function visit(path, depth) {
    assert(depth <= 5, 'unexpected native session directory depth');
    let entries;
    try { entries = await readdir(path, { withFileTypes: true }); }
    catch (error) { if (error.code === 'ENOENT') return; throw error; }
    for (const entry of entries) {
      const file = join(path, entry.name);
      if (entry.isDirectory()) await visit(file, depth + 1);
      else if (entry.isFile() && entry.name.endsWith('.jsonl')) files.push(file);
    }
  }
  await visit(directory, 0);
  const matches = [];
  for (const file of files) {
    const bytes = await readFile(file);
    assert(bytes.length <= 4 * 1024 * 1024, 'scoped native log exceeded evidence bound');
    const completeBytes = bytes.lastIndexOf(10) + 1;
    if (completeBytes === 0) continue;
    const lines = bytes.subarray(0, completeBytes).toString('utf8').trimEnd().split('\n');
    const header = JSON.parse(lines[0]);
    if (header.id !== sessionId) continue;
    assert.equal(header.type, 'session');
    assert.equal(header.version, 4, 'unrecognized physical format must not be credited');
    assert.equal(header.cwd, cwd, 'native persisted workdir changed');
    const rows = lines.slice(1).map((line, index) => {
      const event = JSON.parse(line);
      assert.equal(typeof event.type, 'string');
      assert.equal(typeof event.seq, 'number');
      return { line: index + 2, sha256: digest(line), event };
    });
    matches.push({ path: relative(root, file), sha256: digest(bytes), bytes: bytes.length,
      completeBytes, incompleteTailBytes: bytes.length - completeBytes, header, rows });
  }
  assert(matches.length <= 1, 'multiple native generations need explicit interpretation');
  return { capturedAt: new Date().toISOString(),
    source: 'Read-only JSON.parse of complete physical native JSONL lines; no replay, decoder finalization, repair, or synthesized events.',
    sessionId, cwd, file: matches[0] ?? null };
}

export function auditCall(snapshot, callId) {
  const rows = snapshot.file?.rows ?? [];
  const asked = rows.filter(({ event }) => event.type === 'approval/asked' && event.data.callId === callId);
  const ids = new Set(asked.map(({ event }) => event.data.id));
  return {
    asked,
    decided: rows.filter(({ event }) => event.type === 'approval/decided' && ids.has(event.data.id)),
    calls: rows.filter(({ event }) => event.type === 'tool/call' && event.data.callId === callId),
    results: rows.filter(({ event }) => event.type === 'tool/result' && event.data.message?.toolCallId === callId),
  };
}

export function physicalChanges(before, after) {
  const oldRows = before.file?.rows ?? [], newRows = after.file?.rows ?? [];
  const oldHashes = new Set(oldRows.map(row => row.sha256));
  const newHashes = new Set(newRows.map(row => row.sha256));
  return {
    source: 'Physical row hash difference, not a claim that native recovery restored the pending approval.',
    removed: oldRows.filter(row => !newHashes.has(row.sha256)),
    added: newRows.filter(row => !oldHashes.has(row.sha256)),
  };
}
