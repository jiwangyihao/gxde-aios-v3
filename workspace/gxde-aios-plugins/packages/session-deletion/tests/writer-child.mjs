// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Independent legal process, using the official owner API.
import { fixture } from './fixture.mjs';
import { SESSION_FORMAT_VERSION } from '@deepseek-ai/dsh-session';
const [root, id, parentSession] = process.argv.slice(2);
const f = await fixture(root);
const writer = parentSession
  ? await f.ctx.sessionPersistence.create({ version: SESSION_FORMAT_VERSION, id, parentSession,
      createdAt: 100, isSeeded: false, origin: 'subagent', delegationDepth: 1 })
  : await f.ctx.sessionPersistence.open(id, 'write');
process.send({ state: 'owned' });
process.on('message', async command => {
  try {
    if (command === 'append') {
      const { events } = await writer.read();
      await writer.append([{ seq: events.length, time: 200, type: 'qa/note', ignorable: true,
        data: { text: 'original foreign writer continues' } }]);
      process.send({ state: 'appended' });
    } else if (command === 'close') {
      await writer.close();
      await f.close();
      process.disconnect();
    }
  } catch (error) { console.error(error); process.exitCode = 1; process.disconnect(); }
});
