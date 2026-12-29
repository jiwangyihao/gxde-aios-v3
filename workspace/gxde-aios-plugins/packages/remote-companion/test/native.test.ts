import { expect, test } from 'bun:test';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import type { Logger, Plugin } from '@deepseek-ai/cordis';
import Gateway from '@deepseek-ai/dsh-api-gateway';
import type { TypertRemoteEventDispatch, TypertRemoteEventOutcome } from '@deepseek-ai/dsh-api-gateway';
import RemoteAccess from '@deepseek-ai/dsh-api-remote-access';
import TypertRegistry from '@deepseek-ai/dsh-typert-registry';
import type { TypertContribution } from '@deepseek-ai/dsh-typert-registry';
import { TYPERT as SESSION_TYPERT } from '@deepseek-ai/dsh-api-session-controller/typert';
import SessionController from '@deepseek-ai/dsh-api-session-controller';
import * as Connection from '@deepseek-ai/dsh-client-connection';
import Credentials from '@deepseek-ai/dsh-credentials-local';
import Sessions, { SessionId } from '@deepseek-ai/dsh-session';
import SessionProjections from '@deepseek-ai/dsh-session-projection';
import SessionQuery from '@deepseek-ai/dsh-session-query-sqlite';
import * as Persistence from '@deepseek-ai/dsh-session-persistence-jsonl';
import Agents from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import Tools from '@deepseek-ai/dsh-tools';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import UserQuestions from '@deepseek-ai/dsh-user-questions';
import { TYPERT as QUESTIONS_TYPERT } from '@deepseek-ai/dsh-user-questions/typert';
import * as ApiRemotes from '@deepseek-ai/dsh-api-remotes';
import { ToolCallId } from '@deepseek-ai/dsh-llm';
import type {} from '@deepseek-ai/dsh-tool-executor-ptc/types';
import DefaultModel from '@deepseek-ai/dsh-agent-default-model';
import Llm from '@deepseek-ai/dsh-llm';
import FileSystem from '@deepseek-ai/dsh-fs-local';
import Attachments from '@deepseek-ai/dsh-attachment-local';
import Uploads from '@deepseek-ai/dsh-client-file-upload';
import Commands from '@deepseek-ai/dsh-commands';
import Workspaces from '@deepseek-ai/dsh-workspace';
import Storage from '@deepseek-ai/dsh-storage';
import * as StorageJson from '@deepseek-ai/dsh-storage-json';
import * as StorageDomain from '@deepseek-ai/dsh-storage-domain';
import * as NativeRemote from 'ds-harness-remote';
import * as plugin from '../src/index.js';
import type { NativeRemoteHost } from '../src/index.js';

const fixture = JSON.parse(await readFile(new URL('../fixtures/native-surfaces.json', import.meta.url), 'utf8'));

/** A real native event-source contribution replaying the source-backed fixture.
 * Gateway, Peer, dispatch, cancellation and persistence are the upstream objects,
 * not substitutes. The only produced values are native application event inputs.
 */
class FixtureEvents {
  #queue: TypertRemoteEventDispatch[] = [];
  #wake?: () => void;
  push(value: TypertRemoteEventDispatch) { this.#queue.push(value); this.#wake?.(); }
  async *stream(signal: AbortSignal): AsyncIterable<TypertRemoteEventDispatch> {
    const abort = () => this.#wake?.();
    signal.addEventListener('abort', abort, { once: true });
    try {
      while (!signal.aborted) {
        const value = this.#queue.shift();
        if (value) { yield value; continue; }
        const gate = Promise.withResolvers<void>();
        this.#wake = gate.resolve;
        await gate.promise;
      }
    } finally { signal.removeEventListener('abort', abort); this.#wake = undefined; }
  }
}

async function mount(ctx: Context, implementation: Plugin, config?: object) {
  const fiber = ctx.plugin(implementation, config);
  await fiber.await();
  return fiber;
}

async function nativeHost(directory: string) {
  const ctx = new Context();
  try {
    await mount(ctx, TypertRegistry);
    await mount(ctx, RemoteAccess);
    await mount(ctx, Credentials, { dshHome: directory, watch: false });
    await mount(ctx, Connection);
    await mount(ctx, Gateway, {});
    await mount(ctx, Sessions);
    await mount(ctx, SessionProjections);
    await mount(ctx, Agents);
    await mount(ctx, Llm);
    await mount(ctx, Commands);
    await mount(ctx, DefaultModel, { provider: 'offline-fixture', model: 'offline-fixture' });
    await mount(ctx, FileSystem, { cwd: directory });
    await mount(ctx, Attachments, { dshHome: directory });
    await mount(ctx, Persistence, { root: join(directory, 'sessions'), compression: 'none' });
    await mount(ctx, Storage);
    await mount(ctx, StorageJson, { root: join(directory, 'storage') });
    await mount(ctx, StorageDomain, { backend: 'json' });
    await mount(ctx, Workspaces);
    await mount(ctx, Uploads);
    await mount(ctx, SessionQuery, { path: ':memory:', openAt: 'never' });
    await mount(ctx, {
      inject: ['typert'],
      apply(scope: Context) { scope.typert.register(SESSION_TYPERT as TypertContribution); },
    });
    await mount(ctx, SessionController, { nativeOpen: false });
    return ctx;
  } catch (error) { await ctx.fiber.dispose(); throw error; }
}

function changed(view: plugin.CompanionPeer, predicate: (state: plugin.CompanionSnapshot) => boolean) {
  const gate = Promise.withResolvers<plugin.CompanionSnapshot>();
  const release = view.subscribe(state => { if (predicate(state)) gate.resolve(state); });
  return gate.promise.finally(release);
}

test('real native sessions and authenticated event responses share first settlement and disconnect lifecycle', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'gxde-remote-native-'));
  const ctx = await nativeHost(directory);
  try {
    const stream = new FixtureEvents();
    const eventFiber = await mount(ctx, {
      inject: ['typertGateway'],
      apply(scope: Context) {
        scope.effect(() => scope.typertGateway.registerRemoteEvents(signal => stream.stream(signal), { home: directory }));
      },
    });
    await mount(ctx, SystemPrompt, { includeHarnessIdentity: false, includeRuntimeContext: false });
    await mount(ctx, Tools);
    await mount(ctx, AgentLoop, { agents: [] });
    const ownSession = await ctx.agents.create({ sessionId: SessionId('fixture-session'), meta: { cwd: directory } });
    const agent = ownSession.agent;
    const fiber = await mount(ctx, plugin, { hostId: 'fixture-host', statusIntervalMs: 0 });
    const service = ctx.gxdeRemoteCompanion;
    const passive = new Connection.Peer(ctx, { principal: { kind: 'owner' }, interactions: 'none' });
    await expect(service.openPeer(passive)).rejects.toMatchObject({ code: 'gateway/interactions-forbidden' });
    await passive.dispose();
    const firstPeer = new Connection.Peer(ctx, { principal: { kind: 'owner' } });
    const secondPeer = new Connection.Peer(ctx, { principal: { kind: 'owner' } });
    const first = await service.openPeer(firstPeer);
    const second = await service.openPeer(secondPeer);
    expect(first.snapshot().sessions.map(row => row.sessionId)).toEqual([SessionId('fixture-session')]);
    expect(first.snapshot().sessions[0]).toMatchObject({ agentAvailable: true, running: false });

    const result = Promise.withResolvers<TypertRemoteEventOutcome>();
    void result.promise.catch(() => {});
    const requestLifetime = new AbortController();
    const request = { ...fixture.events.approval.request, agent, signal: requestLifetime.signal };
    stream.push({
      event: fixture.events.approval.event,
      request,
      context: { value: agent.ctx, subject: agent, agentId: agent.id },
      resolve: result.resolve, reject: result.reject,
    });
    const before = await changed(first, state => state.pending.length === 1);
    const competing = await changed(second, state => state.pending.length === 1);
    const eventId = before.pending[0].eventId;
    expect(competing.pending[0].eventId).toBe(eventId);
    const extraLifetime = new AbortController();
    const extra = await ctx.typertGateway.wireStream.open('$events', { args: {} }, { async *[Symbol.asyncIterator]() {} }, firstPeer, extraLifetime.signal);
    const extraIterator = extra[Symbol.asyncIterator]();
    const opening = (await extraIterator.next()).value as { clientId: string };
    const foreignReply = await ctx.connection.createSharedFetchHandler('/api').fetch(new Request('http://localhost/api/$events/result', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ ...fixture.responses.approval, payload: { args: { ...fixture.responses.approval.payload.args, clientId: opening.clientId, eventId } } }),
    }), secondPeer);
    expect((await foreignReply.json()).result.error.code).toBe('gateway/interactions-forbidden');
    expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([{ event: 'approval/request', agentId: fixture.events.approval.agentId }]);
    extraLifetime.abort();
    await extraIterator.return?.();
    await first.reconnect();
    const approvalRedelivered = await changed(first, state => state.pending.some(item => item.eventId === eventId));
    expect(approvalRedelivered.pending[0].eventId).toBe(eventId);
    await expect(first.respondApproval(before.pending[0], 'allowed-once')).rejects.toThrow('native-generation-changed');
    expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([{ event: 'approval/request', agentId: fixture.events.approval.agentId }]);
    const secondCancelled = changed(second, state => state.pending.length === 0);
    expect(await first.respondApproval(approvalRedelivered.pending[0], 'allowed-once')).toEqual({ status: 'accepted', eventId });
    expect(await result.promise).toEqual(fixture.responses.approval.payload.args.outcome);
    await secondCancelled;
    expect(await second.respondApproval(competing.pending[0], 'rejected')).toEqual({ status: 'already-settled', eventId });
    expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([]);

    // Reconnect cannot replay an answer. Only new native delivery may reappear.
    const questionResult = Promise.withResolvers<TypertRemoteEventOutcome>();
    void questionResult.promise.catch(() => {});
    const questionSignal = new AbortController();
    stream.push({
      event: fixture.events.question.event,
      request: { questions: fixture.events.question.request.questions, agent, signal: questionSignal.signal },
      context: { value: agent.ctx, subject: agent, agentId: agent.id },
      resolve: questionResult.resolve, reject: questionResult.reject,
    });
    const questionState = await changed(first, state => state.pending.some(item => item.event === 'user-questions/request'));
    const questionId = questionState.pending[0].eventId;
    const generation = first.snapshot().generation;
    await Promise.all([first.reconnect(), first.reconnect()]);
    const redelivered = await changed(first, state => state.pending.some(item => item.eventId === questionId));
    expect(redelivered.generation).toBe(generation + 1);
    await expect(first.answerQuestion(questionState.pending[0], fixture.answer)).rejects.toThrow('native-generation-changed');
    await expect(first.rejectQuestion(questionState.pending[0])).rejects.toThrow('native-generation-changed');
    expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([{ event: 'user-questions/request', agentId: fixture.events.question.agentId }]);
    await expect(first.answerContinuedQuestion(redelivered, 'fixture-session', 'fixture-call-open', fixture.answer)).rejects.toThrow('question-not-continued');
    expect(await first.answerQuestion(redelivered.pending[0], fixture.answer)).toEqual({ status: 'accepted', eventId: questionId });
    expect(await questionResult.promise).toEqual(fixture.responses.question.payload.args.outcome);

    await firstPeer.dispose();
    expect(first.snapshot().status).toBe('disconnected');
    expect(first.snapshot().pending).toEqual([]);
    await expect(first.respondApproval(approvalRedelivered.pending[0], 'allowed-once')).rejects.toThrow('native-stream-not-ready');
    await fiber.dispose();
    expect(second.snapshot().status).toBe('closed');
    expect(ctx.get('gxdeRemoteCompanion')).toBeUndefined();
    // Borrowed peers remain caller-owned; unloading this plugin must not revoke them.
    expect(secondPeer.signal.aborted).toBe(false);
    await secondPeer.dispose();
    await eventFiber.dispose();
    await ownSession.dispose();
  } finally {
    await ctx.fiber.dispose();
    await rm(directory, { recursive: true, force: true });
  }
}, 10000);

test('N04 native eventId contenders settle once across reconnect and Peer disposal; no physical pairing claim', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'gxde-n04-native-race-'));
  const ctx = await nativeHost(directory);
  const peers: Connection.Peer[] = [];
  try {
    const stream = new FixtureEvents();
    await mount(ctx, {
      inject: ['typertGateway'],
      apply(scope: Context) {
        scope.effect(() => scope.typertGateway.registerRemoteEvents(signal => stream.stream(signal), { home: directory }));
      },
    });
    await mount(ctx, SystemPrompt, { includeHarnessIdentity: false, includeRuntimeContext: false });
    await mount(ctx, Tools);
    await mount(ctx, AgentLoop, { agents: [] });
    const ownSession = await ctx.agents.create({ sessionId: SessionId('fixture-session'), meta: { cwd: directory } });
    await mount(ctx, plugin, { hostId: 'n04-isolated-host', statusIntervalMs: 0 });
    const counters = { modelRequests: 0, toolExecutions: 0 };
    ctx.on('llm/stream', (_, next) => { counters.modelRequests++; return next(); }, { global: true, prepend: true });
    ctx.on('tools/execute', (_, next) => { counters.toolExecutions++; return next(); }, { global: true, prepend: true });
    for (let index = 0; index < 2; index++) peers.push(new Connection.Peer(ctx, { principal: { kind: 'owner' } }));
    const views = await Promise.all(peers.map(peer => ctx.gxdeRemoteCompanion.openPeer(peer)));
    const emitApproval = () => {
      const result = Promise.withResolvers<TypertRemoteEventOutcome>();
      void result.promise.catch(() => {});
      let settlements = 0;
      const lifetime = new AbortController();
      stream.push({
        event: fixture.events.approval.event,
        request: { ...fixture.events.approval.request, agent: ownSession.agent, signal: lifetime.signal },
        context: { value: ownSession.agent.ctx, subject: ownSession.agent, agentId: ownSession.agent.id },
        resolve: value => { settlements++; result.resolve(value); }, reject: result.reject,
      });
      return { outcome: result.promise, settlements: () => settlements };
    };
    const decisions = ['allowed-once', 'rejected'] as const;
    for (const leader of [0, 1]) {
      const request = emitApproval();
      const delivered = await Promise.all(views.map(view => bounded(changed(view, state => state.pending.length === 1), 'race delivery')));
      const cards = delivered.map(state => state.pending[0]!);
      const eventId = cards[0]!.eventId;
      expect(cards[1]!.eventId).toBe(eventId);
      expect(cards[1]!.clientId).not.toBe(cards[0]!.clientId);
      if (leader === 0) {
        const stale = cards[0]!;
        await bounded(views[0]!.reconnect(), 'race reconnect');
        const restored = await bounded(changed(views[0]!, state => state.pending.some(item => item.eventId === eventId)), 'race redelivery');
        cards[0] = restored.pending.find(item => item.eventId === eventId)!;
        expect(cards[0].clientId).not.toBe(stale.clientId);
        await expect(views[0]!.respondApproval(stale, 'allowed-once')).rejects.toThrow('native-generation-changed');
        expect(request.settlements()).toBe(0);
      }
      const follower = 1 - leader;
      // Start both submissions before awaiting either. The upstream wire may
      // acknowledge a stale result too; only the native event outcome is a grant.
      const receipts = await bounded(Promise.all([
        views[leader]!.respondApproval(cards[leader]!, decisions[leader]!),
        views[follower]!.respondApproval(cards[follower]!, decisions[follower]!),
      ]), 'concurrent opposite decisions');
      expect(receipts.every(receipt => receipt.eventId === eventId)).toBe(true);
      expect(await bounded(request.outcome, 'race settlement')).toEqual({ kind: 'result', value: decisions[leader] });
      expect(request.settlements()).toBe(1);
      expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([]);
      for (const view of views) await bounded(changed(view, state => state.pending.length === 0), 'race card removal');
      expect(await views[follower]!.respondApproval(cards[follower]!, decisions[follower]!)).toEqual({ status: 'already-settled', eventId });
    }
    const pending = emitApproval();
    const delivered = await Promise.all(views.map(view => bounded(changed(view, state => state.pending.length === 1), 'disconnect delivery')));
    const reconnecting = bounded(views[0]!.reconnect(), 'revocation during reconnect');
    const disposing = peers[0]!.dispose();
    await expect(reconnecting).rejects.toThrow('native-peer-disconnected');
    await disposing;
    expect(views[0]!.snapshot().status).toBe('disconnected');
    await expect(views[0]!.respondApproval(delivered[0]!.pending[0]!, 'allowed-once')).rejects.toThrow('native-stream-not-ready');
    expect(pending.settlements()).toBe(0);
    expect(ctx.typertGateway.getPendingRemoteEvents()).toEqual([{ event: 'approval/request', agentId: 'fixture-session' }]);
    await views[1]!.respondApproval(delivered[1]!.pending[0]!, 'rejected');
    expect(await bounded(pending.outcome, 'remaining live Peer decision')).toEqual({ kind: 'result', value: 'rejected' });
    expect(pending.settlements()).toBe(1);
    expect(counters).toEqual({ modelRequests: 0, toolExecutions: 0 });
    await ownSession.dispose();
  } finally {
    await Promise.all(peers.map(peer => peer.dispose()));
    await ctx.fiber.dispose();
    await rm(directory, { recursive: true, force: true });
  }
}, 10000);

/** 0.6.9 exports these concrete runtime constructors although public.d.ts only
 * declares the plugin facade; dist/index.js:119972-120305,122395-122414 is evidence.
 * Production uses its already-provided dshRemote service, never this test setup.
 */
interface RuntimeExports {
  resolveConfig(input: object, env: Record<string, string | undefined>): unknown;
  IdentityStore: new (options: { directory: string; role: 'host' }) => unknown;
  HostPluginRuntime: new (config: unknown, identity: unknown, logger: Logger) => NativeRemoteHost & { start(): Promise<void>; close(): Promise<void> };
}

test('ds-harness-remote 0.6.9 real offline runtime is read-only and unloads through Cordis', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'gxde-native-remote-runtime-'));
  const ctx = new Context();
  const native = NativeRemote as unknown as RuntimeExports;
  try {
    const pluginFiber = await mount(ctx, plugin, { statusIntervalMs: 0 });
    const runtime = new native.HostPluginRuntime(
      native.resolveConfig({ enabled: true, role: 'host', deviceName: 'Isolated fixture', codex: { enabled: false }, acp: { enabled: false }, terminal: { enabled: false }, hostControl: { enabled: false } }, {}),
      new native.IdentityStore({ directory, role: 'host' }),
      ctx.logger('isolated-native-remote'),
    );
    const nativeFiber = await mount(ctx, {
      async apply(scope: Context) {
        scope.effect(() => () => runtime.close());
        await runtime.start();
        scope.provide('dshRemote', runtime);
      },
    });
    // Injection activation is Cordis-owned, not a synthetic host method.
    const observed = Promise.withResolvers<plugin.RemoteStatus>();
    const release = ctx.gxdeRemoteCompanion.subscribe(status => { if (status.available) observed.resolve(status); });
    const status = await observed.promise.finally(release);
    expect(status).toMatchObject({ available: true, configured: false, online: false, connectedClients: [], pairing: null });
    expect(status.hostId).toBeString();
    expect(await ctx.gxdeRemoteCompanion.refreshRemote()).toEqual(status);
    expect(JSON.stringify(status)).not.toContain('privateKey');
    await nativeFiber.dispose();
    expect(ctx.gxdeRemoteCompanion.status()).toMatchObject({ available: false, pairing: null });
    await pluginFiber.dispose();
  } finally {
    await ctx.fiber.dispose();
    await rm(directory, { recursive: true, force: true });
  }
}, 10000);

test('companion follows real native Host replacement without retaining the old identity', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'gxde-native-remote-replacement-'));
  const ctx = new Context();
  const native = NativeRemote as unknown as RuntimeExports;
  const runtimes = ['first', 'replacement'].map(name => new native.HostPluginRuntime(
    native.resolveConfig({ enabled: true, role: 'host', deviceName: name, codex: { enabled: false },
      acp: { enabled: false }, terminal: { enabled: false }, hostControl: { enabled: false } }, {}),
    new native.IdentityStore({ directory: join(directory, name), role: 'host' }),
    ctx.logger('isolated-native-replacement'),
  ));
  try {
    await mount(ctx, plugin, { statusIntervalMs: 0 });
    let provider!: Context;
    await mount(ctx, { async apply(scope: Context) {
      provider = scope;
      scope.effect(() => async () => { await Promise.all(runtimes.map(runtime => runtime.close())); });
      await Promise.all(runtimes.map(runtime => runtime.start()));
      scope.provide('dshRemote', runtimes[0]);
    } });
    const observed = Promise.withResolvers<plugin.RemoteStatus>();
    const release = ctx.gxdeRemoteCompanion.subscribe(status => { if (status.available) observed.resolve(status); });
    const first = await observed.promise.finally(release);
    expect(first.hostId).toBe(runtimes[0]!.hostStatus().deviceId!);
    await runtimes[0]!.close();
    (provider as Context & { dshRemote: NativeRemoteHost }).dshRemote = runtimes[1]!;
    const replacement = await ctx.gxdeRemoteCompanion.refreshRemote();
    expect(replacement.hostId).toBe(runtimes[1]!.hostStatus().deviceId!);
    expect(replacement.hostId).not.toBe(first.hostId);
    expect(replacement).toMatchObject({ available: true, configured: false, authorized: false,
      online: false, pairing: null, connectedClients: [] });
  } finally {
    await ctx.fiber.dispose();
    await rm(directory, { recursive: true, force: true });
  }
}, 10000);

function bounded<T>(operation: Promise<T>, step: string): Promise<T> {
  const gate = Promise.withResolvers<T>();
  const timer = setTimeout(() => gate.reject(new Error(`Native lifecycle stalled: ${step}`)), 1500);
  void operation.then(gate.resolve, gate.reject);
  return gate.promise.finally(() => clearTimeout(timer));
}

test('native timed wait releases on reconnect and continued answers use the distinct authenticated endpoint', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'gxde-native-question-'));
  const ctx = await nativeHost(directory);
  try {
    await mount(ctx, SystemPrompt, { includeHarnessIdentity: false, includeRuntimeContext: false });
    await mount(ctx, Tools);
    await mount(ctx, AgentLoop, { agents: [] });
    await mount(ctx, UserQuestions);
    await mount(ctx, {
      inject: ['typert'],
      apply(scope: Context) { scope.typert.register(QUESTIONS_TYPERT as TypertContribution); },
    });
    await mount(ctx, ApiRemotes);
    const handle = await ctx.agents.create({ sessionId: SessionId('fixture-session'), meta: { cwd: directory } });
    const agent = handle.agent;
    // Native maintenance owns the idle phase. A continued answer can be queued
    // and inspected without running any model or installing a fake LLM provider.
    const maintenance = agent.runMaintenance(async signal => {
      const gate = Promise.withResolvers<void>();
      if (signal.aborted) return;
      signal.addEventListener('abort', () => gate.resolve(), { once: true });
      await gate.promise;
    });
    await mount(ctx, plugin, { statusIntervalMs: 0 });
    const peer = new Connection.Peer(ctx, { principal: { kind: 'owner' } });
    const view = await ctx.gxdeRemoteCompanion.openPeer(peer);
    const callId = ToolCallId(fixture.responses.claim.payload.args.callId);
    const asked = ctx.userQuestions.askTimed({ agent, questions: fixture.events.question.request.questions }, callId, fixture.waitFrame.remainingMs);
    void asked.catch(() => {});
    const pending = await changed(view, state => state.pending.some(request => request.event === 'user-questions/request'));
    const eventId = pending.pending[0].eventId;
    const claim = await view.claimQuestionWait(pending.pending[0]);
    const iterator = claim[Symbol.asyncIterator]();
    const first = await iterator.next();
    expect(first.done).toBe(false);
    expect(first.value.remainingMs).toBeGreaterThan(0);
    expect(first.value.remainingMs).toBeLessThanOrEqual(fixture.waitFrame.remainingMs);
    await expect(view.claimQuestionWait(pending.pending[0])).rejects.toThrow('question-already-claimed');
    const ended = iterator.next().then(value => ({ value }), error => ({ error }));
    await bounded(view.reconnect(), 'timed reconnect');
    expect(await bounded(ended, 'old claim cancellation')).toMatchObject({ error: { code: 'gateway/cancelled' } });
    const reappeared = await bounded(changed(view, state => state.pending.some(request => request.eventId === eventId)), 'question redelivery');
    expect(reappeared.pending[0].eventId).toBe(eventId);
    await expect(view.claimQuestionWait(pending.pending[0])).rejects.toThrow('native-generation-changed');
    await expect(view.rejectQuestion(pending.pending[0], 'ASK_TIMED_OUT')).rejects.toThrow('native-generation-changed');
    const nextClaim = await view.claimQuestionWait(reappeared.pending[0]);
    const nextIterator = nextClaim[Symbol.asyncIterator]();
    expect((await bounded(nextIterator.next(), 'new claim opening')).done).toBe(false);
    await bounded(view.rejectQuestion(reappeared.pending[0], 'ASK_TIMED_OUT'), 'question timeout response');
    expect(await bounded(asked, 'native timed ask settlement')).toEqual({ pending: true, callId });
    const settledClaim = nextIterator.next().then(value => ({ value }), error => ({ error }));
    expect(await bounded(settledClaim, 'new claim cancellation')).toMatchObject({ error: { code: 'gateway/cancelled' } });

    // Real session replay drives the real UserQuestions projection. No synthetic
    // response handler or hand-written session/answer service participates.
    const continued = JSON.parse(await readFile(new URL('../fixtures/continued-question.json', import.meta.url), 'utf8'));
    agent.session.append('tool/ptc-dispatch-start', {
      rootCallId: continued.data.rootCallId,
      parentCallId: continued.data.parentCallId,
      subCallId: continued.data.subCallId,
      name: continued.data.name,
      arguments: continued.data.arguments,
    });
    agent.session.append(continued.type, continued.data);
    const continuedObservation = await bounded(changed(view, state => state.projections['fixture-session']?.values.userQuestions?.active.some(question => question.state === 'continued') === true), 'continued projection');
    const late = fixture.responses.continued.payload.args;
    await view.reconnect();
    await expect(view.answerContinuedQuestion(continuedObservation, late.agentId, late.callId, late.answer)).rejects.toThrow('native-generation-changed');
    expect(agent.inbox.nextStep).toEqual([]);
    const currentObservation = view.snapshot();
    expect(await view.answerContinuedQuestion(currentObservation, late.agentId, late.callId, late.answer)).toBe(true);
    expect(agent.inbox.nextStep.map(message => message.source)).toEqual([{ kind: 'user-question-reply', callId: late.callId, outcome: 'answered' }]);
    await expect(view.answerContinuedQuestion(currentObservation, late.agentId, late.callId, late.answer)).rejects.toMatchObject({ code: 'REPLY_QUEUED' });
    await bounded(handle.dispose(), 'agent disposal');
    await bounded(maintenance, 'maintenance completion');
    await peer.dispose();
    expect(view.snapshot().status).toBe('disconnected');
  } finally {
    await ctx.fiber.dispose();
    await rm(directory, { recursive: true, force: true });
  }
}, 10000);
