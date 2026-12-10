// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Read-only cold process over the synthetic persisted profile.
import { fixture, snapshot } from './fixture.mjs';
const [root, ...ids] = process.argv.slice(2);
const f = await fixture(root);
try {
  const sessions = {};
  for (const id of ids) sessions[id] = await snapshot(f.ctx, id);
  process.stdout.write(JSON.stringify(sessions));
} finally { await f.close(); }
