import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { writeFileAtomic } from '@deepseek-ai/dsh-atomic-write';

/** A Host-local receipt of an ordinary HTTP fork, not a DSH header, delegation or authorization. */
export interface ForkSourceReceipt {
  readonly childSessionId: string;
  readonly sourceSessionId: string;
  readonly via: 'observed-http-session/fork';
}

const digest = (id: string) => createHash('sha256').update(id).digest('hex');

/** One immutable relationship per freshly minted child. Reads never enumerate sessions or inspect their content. */
export class ForkReceipts {
  readonly #directory: string;
  readonly #pending = new Map<string, Promise<void>>();
  constructor(root: string, hostId: string) { this.#directory = join(root, digest(hostId)); }
  #file(id: string) { return join(this.#directory, digest(id) + '.json'); }

  async publish(childSessionId: string, sourceSessionId: string): Promise<void> {
    const record: ForkSourceReceipt = {childSessionId, sourceSessionId, via:'observed-http-session/fork'};
    const write = writeFileAtomic(this.#file(childSessionId), JSON.stringify(record), {mode:0o600, dirMode:0o700});
    this.#pending.set(childSessionId, write);
    try { await write; } finally { this.#pending.delete(childSessionId); }
  }

  async lookup(id: string): Promise<ForkSourceReceipt | null> {
    if (typeof id !== 'string' || !id) throw new TypeError('A nonempty child session ID is required');
    const pending = this.#pending.get(id);
    if (pending) await pending;
    let text: string;
    try { text = await readFile(this.#file(id), 'utf8'); }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return null; throw error; }
    let row: Partial<ForkSourceReceipt> | null;
    try { row = JSON.parse(text); } catch { throw new Error('Invalid stored fork receipt'); }
    if (row?.via !== 'observed-http-session/fork' || row.childSessionId !== id ||
        typeof row.sourceSessionId !== 'string' || !row.sourceSessionId || row.sourceSessionId === id) throw new Error('Invalid stored fork receipt');
    return {childSessionId:id, sourceSessionId:row.sourceSessionId, via:row.via};
  }

  async drain(): Promise<void> { await Promise.allSettled(this.#pending.values()); }
}
