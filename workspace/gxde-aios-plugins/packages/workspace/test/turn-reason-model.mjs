// A real local SSE peer for the stock pi-ai provider. Gates affect only the model response;
// no fixture code settles a session, synthesizes lifecycle events or chooses the cancel cause.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';

export async function modelFixture() {
  const model = 'edition-label', provider = 'local-editions', secret = randomUUID();
  const plans = Object.fromEntries(['cancelled', 'peer', 'recovery'].map(role => [role, {
    input: 'Identify the edition ' + randomUUID(), prefix: role + '-' + randomUUID(), calls: 0,
    closed: Promise.withResolvers(), ended: false, finish: undefined,
  }]));
  const failure = Promise.withResolvers();
  // Delayed observers can still inspect the original error without an unhandled rejection.
  failure.promise.catch(() => {});
  const guard = promise => Promise.race([promise, failure.promise]);
  const server = createServer((req, res) => { void (async () => {
    assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
    assert.ok(req.headers.authorization === 'Bearer ' + secret && !req.headers.cookie);
    let size = 0; const chunks = [];
    for await (const part of req) { size += part.length; assert.ok(size <= 512 * 1024); chunks.push(part); }
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    assert.equal(body.model, model); assert.equal(body.stream, true);
    // On recovery the request includes older turns; only the latest human test input owns this call.
    let plan;
    for (const message of body.messages) {
      if (message.role !== 'user') continue;
      const text = typeof message.content === 'string' ? message.content : message.content.map(b => b.text ?? '').join('');
      const match = Object.values(plans).find(p => text === p.input);
      if (match) plan = match;
    }
    assert.ok(plan, 'No matching human request'); assert.equal(++plan.calls, 1, 'Unexpected retry or duplicate request');
    const id = 'chatcmpl-' + randomUUID();
    const send = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id, object:'chat.completion.chunk',
      created:1700000000, model, choices:[{index:0, delta, finish_reason}]}) + '\n\n');
    res.once('close', () => plan.closed.resolve({finished: res.writableEnded}));
    res.writeHead(200, {'content-type':'text/event-stream'});
    send({role:'assistant', content:plan.prefix}, null);
    plan.finish = () => {
      assert.ok(!plan.ended && !res.destroyed, 'The wrong model stream closed');
      plan.ended = true; send({content:' complete'}, null); send({}, 'stop'); res.end('data: [DONE]\n\n');
    };
    if (plan === plans.recovery) plan.finish();
  })().catch(err => { failure.reject(err); res.destroy(); }); });
  server.listen(0, '127.0.0.1'); await once(server,'listening');
  return {model, provider, secret, plans, guard, origin:'http://127.0.0.1:' + server.address().port,
    async close() {
      const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed;
    }};
}
