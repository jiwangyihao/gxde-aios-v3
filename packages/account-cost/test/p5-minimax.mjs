// Only the owned HTTP responses are synthetic; DSH owns routing, streaming, tools and settlement.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {writeFile} from 'node:fs/promises';
import {join, resolve} from 'node:path';
import {setImmediate as yieldToIO} from 'node:timers/promises';
import {expandAssistantStream} from '@deepseek-ai/dsh-llm';

const model = 'MiniMax-M2.1';
const regions = ['CN-label', 'international-label'];

export const accounts = ['p5-minimax-cn', 'p5-minimax-international'].map(key => ({
  key,
  feature: 'F070',
  path: '/v1',
  models: [{id: model, name: model, input: ['text'], contextWindow: 262144, maxTokens: 512, reasoningEfforts: false}],
  directory: [{
    id: model, display_name: model, context_window: 262144, max_tokens: 512, input_modalities: ['text'],
    price_description: 'Synthetic local fixture capabilities; no commercial capacity or tariff claim.',
  }],
  config: {
    api: 'openai-completions',
    displayName: 'MiniMax (synthetic regional fixture)',
    timeoutMs: 8000,
    retryPolicy: {mode: 'normal', maxRetries: 0},
    compat: {
      supportsStore: false,
      supportsDeveloperRole: false,
      supportsReasoningEffort: false,
      supportsStrictMode: false,
      supportsUsageInStreaming: true,
      supportsFinishReason: true,
      maxTokensField: 'max_tokens',
    },
  },
}));

const text = content => typeof content === 'string' ? content
  : (content ?? []).filter(block => block.type === 'text').map(block => block.text).join('');

function chunk(p, step, choices, usage) {
  return 'data: ' + JSON.stringify({
    id: p.requestId + '-' + step, object: 'chat.completion.chunk', created: 1700000000,
    model, choices, ...(usage === undefined ? {} : {usage}),
  }) + '\n\n';
}

function delta(p, step, value, finishReason = null) {
  return chunk(p, step, [{index: 0, delta: value, finish_reason: finishReason}]);
}

function finish(res, p, step, reason) {
  res.end(delta(p, step, {}, reason) + chunk(p, step, [], p.wireUsage[step - 1]) + 'data: [DONE]\n\n');
}

export async function run(e) {
  const saved = accounts.map(account => e.saved(account.key));
  for (const [i, account] of saved.entries()) {
    assert.equal(account.id, accounts[i].key);
    assert.equal(account.nativeProvider, accounts[i].key);
    assert.equal(account.protocol, 'openai');
    assert.ok(account.models.some(entry => entry.id === model));
    assert.ok(new URL(account.baseUrl).hostname === '127.0.0.1', 'An owned loopback account is required');
  }
  assert.ok(saved[0].credentialRef !== saved[1].credentialRef, 'Regional accounts require distinct credential references');
  assert.ok(new URL(saved[0].baseUrl).origin !== new URL(saved[1].baseUrl).origin, 'Regional accounts require distinct receivers');

  const cases = [];
  const turns = accounts.map(({key}, i) => {
    const requestId = randomUUID(), suffix = randomUUID();
    const filename = key + '-目录-甲-' + suffix + '.txt';
    const wireUsage = [0, 1].map(step => {
      const prompt_tokens = 41 + i * 10 + step * 7, completion_tokens = 9 + step * 4;
      return {prompt_tokens, completion_tokens, total_tokens: prompt_tokens + completion_tokens};
    });
    return {
      key, region: regions[i], requestId, marker: 'P5 F070 ' + requestId,
      callId: 'call_' + randomUUID().replaceAll('-', ''), filename, fullPath: join(e.root.workspace, filename),
      input: {file_path: filename, offset: 2, limit: 1},
      fragments: ['{"file_path":"', key + '-目', '录-甲-' + suffix + '.txt","offset":', '2,"limit":', '1}'],
      visible: '受测的私有第二行 ' + randomUUID(), hidden: ['未请求的首行 ' + randomUUID(), '未请求的末行 ' + randomUUID()],
      answerParts: ['MiniMax ' + regions[i] + '：', '私有文件第二行读取完成。'],
      wireUsage, receipts: [], deltas: [], finishes: [], executions: [], reads: [], outcomes: [],
    };
  });
  for (const p of turns) {
    await writeFile(p.fullPath, [p.hidden[0], p.visible, p.hidden[1]].join('\n'), {flag: 'wx', mode: 0o600});
  }

  let active;
  const belongs = actor => active && actor?.agent?.id === active.scope.sessionId
    && actor.callId === active.callId && actor.name === 'read';
  const off = [
    e.ctx.on('agent/assistant-stream', ({agent, frame}) => {
      if (!active || agent.id !== active.scope.sessionId || frame.type !== 'chunk') return;
      const value = frame.chunk;
      if (value.type === 'tool-call-delta' && value.argumentsDelta) {
        active.deltas.push({attemptId: frame.attemptId, index: frame.index, id: value.id, name: value.name, argumentsDelta: value.argumentsDelta});
      }
      if (value.type === 'finish') active.finishes.push({attemptId: frame.attemptId, reason: value.reason.kind});
    }),
    e.ctx.on('tools/execute', (execution, next) => {
      if (belongs(execution)) active.executions.push({
        callId: execution.callId, name: execution.name, args: execution.arguments,
        afterToolFinish: active.finishes.some(item => item.reason === 'tool-calls'),
      });
      return next();
    }),
    e.ctx.on('fs/observed', (target, observation, actor) => {
      if (belongs(actor)) active.reads.push({callId: actor.callId, path: target.displayPath, kind: observation.kind});
    }),
    e.ctx.on('tools/result', (execution, result) => {
      if (belongs(execution)) active.outcomes.push(result);
    }),
  ];

  try {
    // Both receivers reject the other account's turn, including a misrouted first POST.
    for (const p of turns) e.handle(p.key, async ({body, res, receipt}) => {
      assert.equal(active, p, 'A MiniMax turn reached another regional receiver');
      assert.equal(receipt.accountId, p.key);
      assert.equal(receipt.method, 'POST');
      assert.equal(receipt.path, '/v1/chat/completions');
      assert.equal(receipt.credentialMatched, true);
      assert.equal(receipt.cookieAbsent, true);
      assert.equal(body.model, model);
      assert.equal(body.stream, true);
      assert.equal(body.max_tokens, 512);
      assert.equal(body.stream_options?.include_usage, true);
      assert.ok(body.messages.some(message => message.role === 'user' && text(message.content) === p.marker));
      const foreign = turns.find(turn => turn !== p);
      assert.ok(body.messages.every(message => !text(message.content).includes(foreign.marker)
        && !text(message.content).includes(foreign.visible)), 'Cross-account conversation content');
      const definition = body.tools.find(tool => tool.type === 'function' && tool.function?.name === 'read');
      assert.ok(definition?.function.parameters?.properties?.file_path);
      assert.ok(definition.function.parameters.properties.offset && definition.function.parameters.properties.limit);

      const step = p.receipts.length + 1;
      assert.ok(step <= 2, 'Unexpected additional provider POST');
      Object.assign(receipt, {
        feature: 'F070', regionLabel: p.region, requestId: p.requestId, sessionId: p.scope.sessionId,
        step, model: body.model, stream: body.stream, markerMatched: true, readToolAdvertised: true,
      });
      p.receipts.push(receipt);
      if (step === 1) {
        assert.ok(body.messages.every(message => message.role !== 'tool' && !(message.tool_calls?.length)));
        assert.ok(body.messages.every(message => !text(message.content).includes(p.visible)), 'Private file leaked before the read');
        receipt.argumentFragments = 0;
        receipt.utf8SplitAcrossWrites = false;
        res.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-cache'});
        for (const [index, fragment] of p.fragments.entries()) {
          const call = {
            index: 0, ...(index === 0 ? {id: p.callId, type: 'function'} : {}),
            function: {...(index === 0 ? {name: 'read'} : {}), arguments: fragment},
          };
          const bytes = Buffer.from(delta(p, step, {...(index === 0 ? {role: 'assistant'} : {}), tool_calls: [call]}));
          const split = bytes.indexOf(Buffer.from('目'));
          if (split >= 0) {
            res.write(bytes.subarray(0, split + 1));
            await yieldToIO();
            res.write(bytes.subarray(split + 1));
            receipt.utf8SplitAcrossWrites = true;
          } else res.write(bytes);
          receipt.argumentFragments++;
          await yieldToIO();
        }
        finish(res, p, step, 'tool_calls');
      } else {
        const calls = body.messages.flatMap(message => message.role === 'assistant' ? (message.tool_calls ?? []) : []);
        const results = body.messages.filter(message => message.role === 'tool');
        assert.equal(calls.length, 1);
        assert.equal(results.length, 1);
        assert.equal(calls[0].id, p.callId);
        assert.equal(calls[0].type, 'function');
        assert.equal(calls[0].function.name, 'read');
        assert.deepEqual(JSON.parse(calls[0].function.arguments), p.input);
        assert.equal(results[0].tool_call_id, p.callId);
        const assistantIndex = body.messages.findIndex(message => message.role === 'assistant' && message.tool_calls?.some(call => call.id === p.callId));
        assert.ok(assistantIndex >= 0 && body.messages.indexOf(results[0]) > assistantIndex);
        p.toolResultText = text(results[0].content);
        assert.ok(p.toolResultText.includes('2: ' + p.visible));
        assert.ok(p.hidden.every(line => !p.toolResultText.includes(line)));
        receipt.toolCallId = calls[0].id;
        receipt.correlatedToolResult = results[0].tool_call_id === calls[0].id;
        receipt.privateSecondLineMatched = true;
        receipt.unrequestedLinesAbsent = true;
        res.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-cache'});
        for (const part of p.answerParts) res.write(delta(p, step, {content: part}));
        finish(res, p, step, 'stop');
      }
    });

    for (const p of turns) {
      p.scope = await e.session();
      const selected = await e.select(p.scope, p.key, model);
      assert.deepEqual(selected, {provider: p.key, model});
      assert.deepEqual(e.cost.getRoute(p.scope), {scope: p.scope, accountId: p.key, model});
      const {agent} = await e.ctx.sessionController.resolveAgent(p.scope.sessionId);
      assert.equal(agent.session.header.cwd, e.root.workspace);
      assert.equal(agent.ctx.tools.get('read', agent)?.name, 'read');
      assert.equal(e.cost.listRequests(p.scope).length, 0);
      active = p;
      const receiptStart = e.receipts.length;
      const {cursor} = await e.rpc('session/state', {request: {sessionId: p.scope.sessionId}});
      const accepted = await e.rpc('session/prompt', {request: {
        sessionId: p.scope.sessionId, requestId: p.requestId, mode: 'queue', content: [{type: 'text', text: p.marker}],
      }});
      assert.equal(accepted.accepted, true);
      const waited = await e.rpc('session/wait', {request: {sessionId: p.scope.sessionId, timeoutMs: 5000}});
      e.assertReceivers();
      assert.equal(waited.reason, 'idle');
      const received = e.receipts.slice(receiptStart).filter(receipt => receipt.method === 'POST');
      assert.equal(received.length, 2);
      assert.deepEqual(received.map(receipt => receipt.id), p.receipts.map(receipt => receipt.id));
      assert.equal(new Set(received.map(receipt => receipt.id)).size, 2);
      assert.ok(received.every(receipt => receipt.accountId === p.key && receipt.requestId === p.requestId
        && receipt.sessionId === p.scope.sessionId && receipt.credentialMatched && receipt.cookieAbsent));
      assert.equal(p.receipts[0].utf8SplitAcrossWrites, true);
      assert.equal(p.receipts[0].argumentFragments, p.fragments.length);
      assert.equal(p.receipts[1].correlatedToolResult, true);

      const events = (await e.events(p.scope)).filter(event => event.seq > cursor);
      const of = type => events.filter(event => event.type === type);
      const users = of('user/message').filter(event => event.data.source?.rpcId === p.requestId);
      const assistants = of('assistant/message'), calls = of('tool/call'), results = of('tool/result'), ends = of('turn/end');
      assert.equal(users.length, 1);
      assert.equal(assistants.length, 2);
      assert.equal(of('assistant/attempt').length, 0);
      assert.equal(calls.length, 1);
      assert.equal(results.length, 1);
      assert.equal(ends.length, 1);
      const [first, second] = assistants, [call] = calls, [result] = results, [end] = ends;
      assert.equal(end.data.reason.kind, 'completed');
      const ordered = [users[0], first, call, result, second, end];
      assert.ok(ordered.every((event, i) => i === 0 || ordered[i - 1].seq < event.seq));
      for (const event of assistants) {
        assert.equal(event.data.message.role, 'assistant');
        assert.equal(event.data.message.source.provider, p.key);
        assert.equal(event.data.message.source.model, model);
      }
      const chunks = assistants.map(event => expandAssistantStream(event.data.stream).map(entry => entry.chunk));
      const durableDeltas = chunks[0].filter(value => value.type === 'tool-call-delta' && value.argumentsDelta);
      assert.deepEqual(durableDeltas.map(value => value.argumentsDelta), p.fragments);
      assert.deepEqual(p.deltas.map(value => value.argumentsDelta), p.fragments);
      assert.ok(p.deltas.every(value => value.id === p.callId && value.name === 'read'));
      assert.deepEqual(p.finishes.map(value => value.reason), ['tool-calls', 'stop']);
      assert.deepEqual(chunks.flatMap(values => values.filter(value => value.type === 'finish').map(value => value.reason.kind)), ['tool-calls', 'stop']);
      assert.equal(first.data.message.content.length, 1);
      const assembled = first.data.message.content[0];
      assert.equal(assembled.type, 'tool-call');
      assert.equal(assembled.id, p.callId);
      assert.equal(assembled.name, 'read');
      assert.deepEqual(JSON.parse(assembled.arguments), p.input);
      assert.deepEqual(second.data.message.content, [{type: 'text', text: p.answerParts.join('')}]);
      assert.deepEqual(chunks[1].filter(value => value.type === 'text-delta').map(value => value.text), p.answerParts);
      assert.equal(call.data.callId, p.callId);
      assert.equal(call.data.name, 'read');
      assert.deepEqual(JSON.parse(call.data.arguments), p.input);
      assert.deepEqual(result.sourceEventSeqs, [call.seq]);
      assert.equal(result.data.message.toolCallId, p.callId);
      assert.equal(result.data.message.role, 'tool');
      assert.equal(result.data.message.isError ?? false, false);
      assert.equal(p.executions.length, 1);
      assert.equal(p.reads.length, 1);
      assert.equal(p.outcomes.length, 1);
      const [execution] = p.executions, [read] = p.reads, [outcome] = p.outcomes;
      assert.deepEqual(execution.args, p.input);
      assert.equal(execution.afterToolFinish, true);
      assert.equal(read.kind, 'present');
      assert.equal(resolve(e.root.workspace, read.path), p.fullPath);
      assert.equal(outcome.isError, false);
      assert.equal(outcome.value.path, p.fullPath);
      assert.deepEqual(outcome.value.lines, [{number: 2, text: p.visible}]);
      assert.deepEqual(result.data.message.content, outcome.content);
      assert.equal(text(result.data.message.content), p.toolResultText);

      const records = e.cost.listRequests(p.scope);
      assert.equal(records.length, 2);
      const settlements = records.map((record, i) => {
        const event = assistants[i], wire = p.wireUsage[i];
        assert.equal(record.id, 'native:' + event.seq);
        assert.deepEqual(record.scope, p.scope);
        assert.equal(record.accountId, p.key);
        assert.equal(record.model, model);
        assert.equal(record.usageSource, 'native-normalized');
        assert.deepEqual(record.native, {provider: p.key, seq: event.seq, turn: event.data.turn, step: event.data.step, eventType: event.type});
        assert.deepEqual(record.usage, {inputTokens: wire.prompt_tokens, outputTokens: wire.completion_tokens, totalTokens: wire.total_tokens});
        assert.equal(record.partial, false);
        assert.equal(record.reported, null);
        assert.equal(record.estimate.status, 'unpriced');
        assert.equal(record.estimate.amount, null);
        assert.equal(record.estimate.currency, null);
        return {
          receiptId: p.receipts[i].id, id: record.id, scope: record.scope, accountId: record.accountId, model: record.model,
          usageSource: record.usageSource, usage: record.usage, native: record.native, partial: record.partial,
          reported: record.reported, estimate: {status: record.estimate.status, amount: record.estimate.amount, currency: record.estimate.currency},
        };
      });
      cases.push({
        accountId: p.key, regionLabel: p.region, scope: p.scope, requestId: p.requestId, selected,
        receipts: p.receipts.map(receipt => ({
          id: receipt.id, accountId: receipt.accountId, method: receipt.method, path: receipt.path,
          requestId: receipt.requestId, sessionId: receipt.sessionId, step: receipt.step, model: receipt.model, stream: receipt.stream,
          credentialMatched: receipt.credentialMatched, cookieAbsent: receipt.cookieAbsent, markerMatched: receipt.markerMatched,
          readToolAdvertised: receipt.readToolAdvertised,
          ...(receipt.step === 1 ? {argumentFragments: receipt.argumentFragments, utf8SplitAcrossWrites: receipt.utf8SplitAcrossWrites}
            : {toolCallId: receipt.toolCallId, correlatedToolResult: receipt.correlatedToolResult,
              privateSecondLineMatched: receipt.privateSecondLineMatched, unrequestedLinesAbsent: receipt.unrequestedLinesAbsent}),
        })),
        sourceResponseClaims: p.wireUsage.map((usage, i) => ({
          receiptId: p.receipts[i].id, source: 'synthetic-owned-http', usage,
          finishReason: i === 0 ? 'tool_calls' : 'stop',
        })),
        nativeEvents: {
          user: {type: users[0].type, seq: users[0].seq, rpcId: users[0].data.source.rpcId},
          assistants: assistants.map((event, i) => ({
            type: event.type, seq: event.seq, turn: event.data.turn, step: event.data.step,
            provider: event.data.message.source.provider, model: event.data.message.source.model,
            finish: chunks[i].find(value => value.type === 'finish').reason.kind,
            ...(i === 0 ? {toolCallId: assembled.id, toolName: assembled.name, argumentFragments: durableDeltas.length, argumentsMatched: true}
              : {content: event.data.message.content}),
          })),
          call: {type: call.type, seq: call.seq, callId: call.data.callId, name: call.data.name, argumentsMatched: true},
          result: {type: result.type, seq: result.seq, sourceEventSeqs: result.sourceEventSeqs,
            toolCallId: result.data.message.toolCallId, role: result.data.message.role, isError: result.data.message.isError ?? false,
            originalToolContentMatched: true, providerToolContentMatched: true},
          end: {type: end.type, seq: end.seq, reason: end.data.reason.kind},
        },
        nativeObservations: {
          execute: {callId: execution.callId, name: execution.name, argumentsMatched: true, afterToolFinish: execution.afterToolFinish},
          filesystem: {callId: read.callId, kind: read.kind, privateFileMatched: true},
          outcome: {isError: outcome.isError, returnedLineNumbers: outcome.value.lines.map(line => line.number), exactPrivateLineMatched: true},
          stream: {attemptIds: p.finishes.map(value => value.attemptId), argumentFragments: p.deltas.length, argumentFragmentsMatched: true},
        },
        settlements,
      });
      active = undefined;
    }
    assert.notEqual(cases[0].scope.sessionId, cases[1].scope.sessionId);
    assert.equal(new Set(cases.flatMap(item => item.receipts.map(receipt => receipt.id))).size, 4);
    e.assertReceivers();
    return {F070: {
      title: '工具与流格式一致', protocol: 'openai-completions', model,
      source: 'Two separately configured MiniMax-labelled owned loopback accounts',
      isolation: {distinctReceivers: true, distinctCredentialReferences: true, sameModelName: true, crossAccountReceipts: 0},
      cases,
      limits: [
        'CN-label and international-label identify synthetic accounts, not commercial endpoints, regional availability or MiniMax certification.',
        'Only HTTP model-directory and inference responses are synthetic; native selection, adapter, session, read tool and AccountCost settlement run unchanged.',
        'UTF-8 is split across receiver writes and JSON arguments across SSE events; transport coalescing is not a claim about client socket-read boundaries.',
        'Source usage is fixture-reported token data; native monetary cost and currency remain unknown, not zero or payment evidence.',
        'No commercial credentials, balance queries, model quality, UI rendering, desktop, cancellation or malformed-stream coverage is claimed.',
      ],
    }};
  } finally {
    active = undefined;
    for (const dispose of off) dispose();
  }
}
