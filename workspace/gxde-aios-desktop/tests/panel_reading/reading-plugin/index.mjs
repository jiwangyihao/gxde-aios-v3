// Explicitly loaded test-only Cordis package. No network, model, or account access.
import assert from 'node:assert/strict';

export const name = 'gxde-test-panel-reading';

export function apply(ctx) {
  let revision = 0, expectedScope;
  const listeners = new Set(), actions = [];
  const row = (id, title) => ({ id, title, subtitle: 'Item ' + id,
    action: { id: 'inspect', args: { item: id } } });
  let items = Array.from({ length: 32 }, (_, index) => {
    const number = String(index + 1).padStart(2, '0');
    return row('row-' + number, index === 15 || index === 16 ? 'Shared title' : 'Reading row ' + number);
  });
  const snapshot = () => ({ revision, items });
  const catalog = {
    get revision() { return revision; },
    actions,
    snapshot,
    bindSession(sessionId) {
      assert.equal(expectedScope, undefined);
      assert.equal(typeof sessionId, 'string');
      expectedScope = Object.freeze({ sessionId });
    },
    change(command) {
      assert.equal(command, ['middle', 'end', 'remove'][revision]);
      if (command === 'middle') {
        const index = items.findIndex(item => item.id === 'row-16');
        items = [...items.slice(0, index), row('row-inserted', 'Inserted reading row'), ...items.slice(index)];
      } else if (command === 'end') {
        items = [...items, row('row-33', 'Reading row 33')];
      } else {
        items = items.filter(item => item.id !== 'row-16');
      }
      revision++;
      const value = snapshot();
      for (const emit of listeners) emit(value);
    },
    subscribe(scope, emit) {
      assert.ok(expectedScope);
      assert.deepEqual(scope, expectedScope);
      listeners.add(emit);
      emit(snapshot());
      return () => listeners.delete(emit);
    },
  };
  ctx.provide('panelReadingCatalog', catalog);
  ctx.effect(() => () => listeners.clear());
  ctx.inject(['dshGo'], ctx => {
    ctx.dshGo.panel('reading', {
      view: () => ({ type: 'list', items: { $: 'data.items' } }),
      data: (scope, emit) => catalog.subscribe(scope, emit),
      actions: {
        inspect(scope, event) {
          // This is the actual bridge-dispatched handler, not a supervisor callback.
          assert.ok(expectedScope);
          assert.deepEqual(scope, expectedScope);
          assert.equal(event.surface, 'panel');
          assert.equal(event.id, 'reading');
          assert.equal(event.action, 'inspect');
          const item = event.value?.item;
          assert.deepEqual(event.value, { item });
          assert.ok(items.some(row => row.id === item));
          actions.push(item);
          return [{ type: 'toast', text: 'Inspected ' + item }];
        },
      },
    });
  });
}
