// Local HTTP model fixture shared by compaction and lifecycle proofs. No provider credentials or public endpoint.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { LlmAdapter, attributionHeaders } from '@deepseek-ai/dsh-llm';

const MODEL = 'synthetic-text';
const KNOWN = 'context-sized', UNKNOWN = 'context-unsized', SUMMARY = 'context-summary';
const SUMMARY_TEXT = 'Synthetic notes retained.';
const WINDOW = 8192, OUTPUT_CAP = 64;
const THRESHOLD_RATIO = 0.5, HEADROOM = 64;
const THRESHOLD = Math.floor(Math.min(WINDOW * THRESHOLD_RATIO, WINDOW - OUTPUT_CAP - HEADROOM));
const USAGE = {
  [KNOWN]: {prompt: 96, cached: 24, output: 4},
  [UNKNOWN]: {prompt: 83, cached: 11, output: 4},
  [SUMMARY]: {prompt: 31, cached: 0, output: 8},
};

async function bounded(promise) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('Synthetic fixture boundary timed out')), 4000);
    })]);
  } finally { clearTimeout(timer); }
}

// An independent loopback OpenAI-shaped receiver, not a compaction implementation.
// Only numbers and classifications are retained; request/response content is never logged.
async function localReceiver() {
  const calls = [], plans = [], pending = new Set();
  let failure = false;
  const server = createServer(async (req, res) => {
    try {
      assert.equal(req.method, 'POST');
      const provider = [KNOWN, UNKNOWN, SUMMARY].find(route => req.url === `/${route}/v1/chat/completions`);
      assert.ok(provider);
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const request = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      assert.equal(request.model, MODEL);
      assert.ok(request.messages.length > 0);
      assert.ok(request.messages.every(message => ['system', 'developer', 'user', 'assistant'].includes(message.role)));
      assert.equal(req.headers['user-agent'], attributionHeaders()['user-agent']);
      const usage = USAGE[provider];
      const call = {provider, prompt: usage.prompt, cached: usage.cached, output: usage.output, outcome: 'pending',
        sawSummary: request.messages.some(message => message.role === 'user' && message.content.includes(SUMMARY_TEXT))};
      calls.push(call);
      let outcome = 'success';
      if (provider === SUMMARY) {
        const plan = plans.shift();
        assert.ok(plan, 'Unscheduled summary request');
        pending.add(plan);
        res.once('close', () => {
          if (!res.writableEnded) call.outcome = 'aborted';
          plan.closed.resolve();
        });
        plan.started.resolve();
        outcome = await Promise.race([plan.response.promise, plan.closed.promise.then(() => 'aborted')]);
        pending.delete(plan);
        if (outcome === 'aborted') return;
      }
      call.outcome = outcome;
      res.setHeader('content-type', 'application/json');
      if (outcome === 'failure') {
        res.statusCode = 400;
        res.end(JSON.stringify({error: {code: 'SYNTHETIC_SUMMARY_FAILURE', message: 'Synthetic summary refusal'}}));
        return;
      }
      res.end(JSON.stringify({
        model: MODEL,
        choices: [{index: 0, message: {role: 'assistant', content: provider === SUMMARY ? SUMMARY_TEXT : 'ok'}, finish_reason: 'stop'}],
        usage: {prompt_tokens: usage.prompt, completion_tokens: usage.output, total_tokens: usage.prompt + usage.output,
          prompt_tokens_details: {cached_tokens: usage.cached}},
      }));
    } catch {
      failure = true;
      if (!res.destroyed) { res.statusCode = 500; res.end(); }
    }
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  return {
    origin: `http://127.0.0.1:${server.address().port}`,
    calls,
    get failure() { return failure; },
    plan(outcome) {
      const plan = {started: Promise.withResolvers(), response: Promise.withResolvers(), closed: Promise.withResolvers()};
      plans.push(plan);
      if (outcome) plan.response.resolve(outcome);
      return plan;
    },
    count(provider) { return calls.filter(call => call.provider === provider).length; },
    async close() {
      for (const plan of [...plans, ...pending]) plan.response.resolve('failure');
      server.closeAllConnections();
      await new Promise(resolve => server.close(resolve));
    },
  };
}

// A normal LlmAdapter registration deliberately omits metadata for UNKNOWN.
// Unlike pi-ai's model fallback, this gives the native API genuine absence.
class LocalAdapter extends LlmAdapter {
  constructor(origin) { super(); this.origin = origin; }
  async listModels(provider) { return [await this.resolveModel(provider, MODEL)]; }
  async resolveModel(provider, model, signal) {
    signal?.throwIfAborted();
    assert.ok([KNOWN, UNKNOWN, SUMMARY].includes(provider) && model === MODEL);
    return {provider, id: model, name: 'Synthetic text', defaultMaxTokens: OUTPUT_CAP,
      ...(provider === UNKNOWN ? {} : {context: {contextWindow: WINDOW}})};
  }
  async *stream(options) {
    assert.equal(options.model, MODEL);
    assert.equal(options.purpose === 'compaction', options.provider === SUMMARY);
    const messages = options.messages.map(message => {
      assert.ok(message.content.every(block => block.type === 'text'));
      return {role: message.role, content: message.content.map(block => block.text).join('\n')};
    });
    if (options.system !== undefined) messages.unshift({role: 'system', content: options.system});
    const response = await fetch(`${this.origin}/${options.provider}/v1/chat/completions`, {
      method: 'POST', signal: options.signal,
      headers: {'content-type': 'application/json', ...attributionHeaders()},
      body: JSON.stringify({model: options.model, messages, max_tokens: options.maxTokens, stream: false,
        ...(options.tools?.length ? {tools: options.tools.map(tool => ({type: 'function', function: tool}))} : {})}),
    });
    const body = await response.json();
    if (!response.ok) {
      assert.equal(body.error.code, 'SYNTHETIC_SUMMARY_FAILURE');
      yield {type: 'finish', reason: {kind: 'error', failure: {
        code: 'SYNTHETIC_SUMMARY_FAILURE', message: 'Synthetic summary endpoint refusal', status: response.status,
      }}};
      return;
    }
    const text = body.choices[0].message.content;
    yield {type: 'block-start', index: 0, blockType: 'text'};
    yield {type: 'text-delta', index: 0, text};
    yield {type: 'block-end', index: 0, block: {type: 'text', text}};
    yield {type: 'usage', usage: {
      inputTokens: body.usage.prompt_tokens - body.usage.prompt_tokens_details.cached_tokens,
      cacheReadTokens: body.usage.prompt_tokens_details.cached_tokens,
      outputTokens: body.usage.completion_tokens, totalTokens: body.usage.total_tokens,
    }};
    yield {type: 'finish', reason: {kind: 'stop'}};
  }
}

// Standard Web compaction service and command, with small synthetic budgets and an explicit loopback summary route.
function localCompactionPreset(preset) {
  return {insert:[{id:'context-proof-preset',name:import.meta.resolve('@deepseek-ai/dsh-agent-preset'),
    config:{id:preset,name:'Synthetic context proof',plugins:[
      {id:'compaction',name:'cordis:group',group:true,isolate:{compaction:true,toolResultPruner:true},config:[
        {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{auto:true,thresholdRatio:THRESHOLD_RATIO,
          headroomTokens:HEADROOM,retainTokens:0,maxTokens:OUTPUT_CAP,compactionRetries:0,summarizationProvider:SUMMARY,summarizationModel:MODEL}},
        {id:'command-compact',name:'@deepseek-ai/dsh-command-compact'},
      ]},
    ]}}]};
}

export { MODEL, KNOWN, UNKNOWN, SUMMARY, WINDOW, OUTPUT_CAP, USAGE, THRESHOLD_RATIO, HEADROOM, THRESHOLD,
  bounded, localReceiver, LocalAdapter, localCompactionPreset };
