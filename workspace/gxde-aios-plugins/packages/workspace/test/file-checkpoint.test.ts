import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test.skipIf(process.platform !== 'linux')('F145 restores exact workspace file bytes through the owner panel', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-file-checkpoint-'));
  try {
    const stdout = await testNode(new URL('./file-checkpoint-host.mjs', import.meta.url), home);
    const evidence = stdout.split('\n').filter(line => line.startsWith('GXDE_F145_CHECKPOINT '));
    expect(evidence).toHaveLength(1);
    const report = JSON.parse(evidence[0]!.slice('GXDE_F145_CHECKPOINT '.length));
    expect(report.restored).toBe('已恢复所选文件的内容。');
    expect(report.stale).toContain('保留较新的内容');
    expect(report.retained).toEqual(['Unselected workspace effect.\n', 'Separate local receipt.\n']);
    expect(report.anonymous.status).toBe(401);
    if (process.env.GXDE_CHECKPOINT_EVIDENCE_DIR) {
      const out = resolve(process.env.GXDE_CHECKPOINT_EVIDENCE_DIR);
      await mkdir(out, { recursive: true, mode: 0o700 });
      await writeFile(join(out, 'checkpoint.json'), JSON.stringify(report, null, 2) + '\n', { mode: 0o600 });
    }
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 25000);
