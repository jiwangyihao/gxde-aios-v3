import { describe, expect, test } from 'bun:test';
import { readFile } from 'node:fs/promises';
import { Context } from '@deepseek-ai/cordis';
import type { SessionControlFrame, SessionListValue } from '@deepseek-ai/dsh-api-session-controller';
import type { RemoteEventDownlinkFrame } from '@deepseek-ai/dsh-api-gateway/stream-protocol';
import * as plugin from '../src/index.js';
import type { NativeHostStatus, NativePairingView } from '../src/index.js';

// Each native surface's exact pinned package/source is recorded in provenance.
const fixture = JSON.parse(await readFile(new URL('../fixtures/native-surfaces.json', import.meta.url), 'utf8'));
// W1 owns this frozen wire. Do not copy or update its protocol from this package.
const shared = JSON.parse(await readFile(new URL('../../../../contracts/protocol/samples.json', import.meta.url), 'utf8'));
const events = fixture.events as Record<string, RemoteEventDownlinkFrame>;
const control = fixture.control as SessionControlFrame[];
const list = fixture.list as SessionListValue;

function ready(state: plugin.NativeCompanionState) {
  const generation = state.begin();
  state.event(generation, events.ready);
  state.control(generation, control[0]);
  state.replaceSessions(generation, list);
  return generation;
}

describe('source-backed native state for W4', () => {
  test('drops duplicate, cancelled and old-generation requests; accepts redelivery only after resync', () => {
    const state = new plugin.NativeCompanionState();
    const generation = ready(state);
    state.event(generation, events.approval);
    state.event(generation, events.approval);
    state.event(generation, events.question);
    expect(state.snapshot().pending.map(request => request.event)).toEqual(['approval/request', 'user-questions/request']);
    state.event(generation, events.cancelApproval);
    state.event(generation, events.approval);
    expect(state.snapshot().pending.map(request => request.eventId)).toEqual([fixture.events.question.eventId]);
    state.disconnect(generation);
    state.event(generation, events.approval);
    expect(state.snapshot().status).toBe('disconnected');
    expect(state.snapshot().pending).toEqual([]);
    const next = ready(state);
    state.event(generation, events.approval);
    expect(state.snapshot().pending).toEqual([]);
    state.event(next, events.approval);
    expect(state.snapshot().pending[0].response).toBe('pending');
    state.close();
    state.event(next, events.question);
    expect(state.snapshot().status).toBe('closed');
    expect(state.snapshot().pending).toEqual([]);
  });

  test('preserves native projection cursors and buffers list notifications until baseline', () => {
    const state = new plugin.NativeCompanionState();
    const generation = state.begin();
    state.event(generation, events.ready);
    state.event(generation, events.activity);
    state.event(generation, events.idle);
    state.control(generation, control[0]);
    expect(state.snapshot().status).toBe('syncing');
    state.replaceSessions(generation, list);
    expect(state.snapshot().sessions[0]).toMatchObject({ updatedAt: 2000, running: false });
    state.control(generation, control[1]);
    const latest = state.snapshot();
    state.control(generation, control[2]);
    state.control(generation, control[1]);
    expect(state.snapshot()).toBe(latest);
    expect(state.snapshot().projections['fixture-session'].asOfSeq).toBe(8);
    expect(state.snapshot().projections['fixture-session'].values.userQuestions).toMatchObject({ active: [{ state: 'continued' }] });
    state.event(generation, events.removed);
    expect(state.snapshot().sessions).toEqual([]);
    expect(state.snapshot().projections).toEqual({});
  });

  test('removes a control projection even when the list read no longer contains its session', () => {
    const state = new plugin.NativeCompanionState();
    const generation = state.begin();
    state.event(generation, events.ready);
    state.control(generation, control[0]);
    state.replaceSessions(generation, { items: [] });
    state.event(generation, events.removed);
    expect(state.snapshot().projections).toEqual({});
  });

  test('consumes the shared stale approval/question fixtures without re-creating actionable cards', () => {
    const state = new plugin.NativeCompanionState();
    const generation = ready(state);
    for (const id of ['approval-stale', 'question-stale']) {
      const entry = shared.cases[id];
      for (const frame of entry.frames) state.event(generation, frame.value);
      state.event(generation, entry.frames[0].value);
      expect(state.snapshot().pending).toEqual([]);
      expect(state.settled(entry.request.payload.args.eventId)).toBe(true);
    }
  });

  test('never mutates native input or grants local input through pairing status', () => {
    const host = fixture.hostStatus as NativeHostStatus;
    const pairing = fixture.pairing as NativePairingView;
    const projected = plugin.projectRemoteStatus(host, pairing);
    expect(projected.hostId).toBe('fixture-host');
    expect(projected.connectedClients).toEqual([{ deviceId: 'fixture-phone', name: 'Fixture phone', platform: 'android', mode: 'relay' }]);
    expect(projected.pairing).toMatchObject({ state: 'created', localSaved: false });
    expect(JSON.stringify(projected)).not.toContain('DO-NOT-PUBLISH');
    expect(projected).not.toHaveProperty('localInput');
    expect(projected).not.toHaveProperty('approval');
    expect(projected.pairing).not.toHaveProperty('qrPayload');
    expect(projected.pairing).not.toHaveProperty('serverUrl');
    expect(fixture.pairing.qrPayload).toBe('DO-NOT-PUBLISH');
    expect(Object.isFrozen(projected.pairing?.mobile)).toBe(true);
  });

  test('shared native host/pairing cases preserve claimed, cancelled and absent distinctions', () => {
    const host = shared.cases['remote-status'].response.result.value.host as NativeHostStatus;
    expect(plugin.projectRemoteStatus(host)).toMatchObject({ available: true, online: false, authorized: false, connectedClients: [], pairing: null });
    for (const id of ['remote-pairing-pending', 'remote-pairing-cancelled']) {
      const entry = shared.cases[id];
      const status = plugin.projectRemoteStatus(host, entry.response.result.value);
      expect(status.pairing?.state).toBe(entry.expect.state);
      expect(status.pairing?.localSaved).toBe(entry.expect.localSaved);
      expect(status.pairing).not.toHaveProperty('qrPayload');
    }
    const none = shared.cases['remote-pairing-none'].response.result.value;
    expect(plugin.projectRemoteStatus(host, none).pairing).toBeNull();
    const approved = plugin.projectRemoteStatus(host, { ...fixture.pairing, state: 'approved' });
    expect(approved.pairing?.state).toBe('approved');
    expect(approved.pairing?.localSaved).toBe(false);
  });

  test('a minimal Cordis host loads without remote services and unregisters on disposal', async () => {
    const ctx = new Context();
    const fiber = ctx.plugin(plugin);
    try {
      await fiber.await();
      expect(ctx.gxdeRemoteCompanion.status()).toMatchObject({ available: false, hostId: null, pairing: null });
      expect(await ctx.gxdeRemoteCompanion.refreshRemote()).toEqual(ctx.gxdeRemoteCompanion.status());
      await fiber.dispose();
      expect(ctx.get('gxdeRemoteCompanion')).toBeUndefined();
    } finally { await ctx.fiber.dispose(); }
  });
});
