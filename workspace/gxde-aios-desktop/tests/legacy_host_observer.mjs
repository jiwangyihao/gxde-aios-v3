// Read-only side-effect witness for the private F009 GUI test. No HTTP endpoint or host patch.
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';

const {startPortalHost} = await import(pathToFileURL(process.argv[2]).href);
const host = await startPortalHost(process.argv[3]);
const counts = {created: 0, disposed: 0, sessionEvents: 0, mutatingRequests: 0};
const {ctx} = host;
const controller = ctx.get('sessionController');
const mutations = new Set([
  '/api/session/create', '/api/session/fork', '/api/session/prompt', '/api/session/cancel',
  '/api/session/rename', '/api/session/delete', '/api/session/uploadFileBinary', '/api/fileUploads/upload',
]);
const listeners = [
  ctx.on('session/created', () => { ++counts.created; }),
  ctx.on('session/disposed', () => { ++counts.disposed; }),
  ctx.on('session/event', () => { ++counts.sessionEvents; }),
  ctx.on('connection/request', (req, _res, next) => {
    const path = new URL(req.url, 'http://127.0.0.1').pathname;
    if (req.method === 'POST' && mutations.has(path)) ++counts.mutatingRequests;
    return next();
  }),
];
try {
  console.log('F009_HOST_READY');
  for await (const request of createInterface({input: process.stdin})) {
    if (request !== 'observe') throw new Error('Expected a read-only snapshot request');
    const {items} = await controller.list({}, AbortSignal.timeout(4000));
    console.log(JSON.stringify({sessionIds: items.map(row => row.sessionId).sort(), ...counts}));
  }
} finally {
  for (const dispose of listeners) dispose();
  await host.close();
}
