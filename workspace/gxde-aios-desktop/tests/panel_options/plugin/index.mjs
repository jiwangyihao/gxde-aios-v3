// Test-only native view over the installed Todo service. No second choice store.
import assert from 'node:assert/strict';

export const name = 'gxde-test-panel-options';

export function apply(ctx) {
  ctx.inject(['dshGo', 'gxdeTodo'], child => {
    const todo = child.gxdeTodo;
    let session, ids, shown;
    const handled = [];
    child.provide('optionsWitness', {
      bind(sessionId, rowIds) { assert.equal(session, undefined); session = sessionId; ids = rowIds; },
      handled,
    });
    function check(scope, authority) {
      assert.ok(session && authority?.owner === true);
      assert.deepEqual(scope, { sessionId: session });
    }
    function change(multi) {
      return async (scope, event, authority) => {
        check(scope, authority);
        assert.equal(event.surface, 'panel');
        assert.equal(event.id, 'choose');
        const value = event.value;
        const keys = multi ? ['alpha', 'beta'] : ['status'];
        if (multi) {
          assert.ok(Array.isArray(value.values) && value.values.every(x => keys.includes(x)));
        } else assert.ok(['open', 'done'].includes(value.value));
        const wanted = key => multi ? value.values.includes(key) : value.value === 'done';
        const changed = keys.filter(key => shown[key].done !== wanted(key));
        assert.equal(changed.length, 1);
        const key = changed[0], previous = shown[key];
        const call = { action: event.action, value, row: key, expectedRevision: previous.revision };
        handled.push(call);
        const result = await todo.mutateUsers({ owner: todo.owner, op: 'update', id: previous.id,
          expectedRevision: previous.revision, patch: { done: wanted(key) } });
        call.result = result.ok ? 'saved' : result.code;
        if (!result.ok) throw new Error(result.code);
        return { refresh: true };
      };
    }
    child.dshGo.panel('choose', {
      view(scope, _caps, authority) {
        check(scope, authority);
        shown = Object.fromEntries(Object.entries(ids).map(([key, id]) => [key, todo.getUser({ ...todo.owner, id })]));
        return { type: 'stack', children: [
          { type: 'options', id: 'status', selected: shown.status.done ? 'done' : 'open',
            options: [{ label: 'Open task', value: 'open' }, { label: 'Done task', value: 'done' }] },
          { type: 'options', id: 'tasks', multi: true, selected: ['alpha', 'beta'].filter(key => shown[key].done),
            options: [{ label: 'Task Alpha', value: 'alpha' }, { label: 'Task Beta', value: 'beta' }] },
        ] };
      },
      actions: { status: change(false), tasks: change(true) },
    });
  });
}
