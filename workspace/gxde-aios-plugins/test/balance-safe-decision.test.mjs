import assert from 'node:assert/strict';
import test from 'node:test';
import { encodeDecision, validDecision } from './balance-safe-decision.mjs';

const clean = (phase = 'render-nonzero') => ({phase, value_gate_rejected: false, shape_gate_rejected: false,
  all_nodes_in_dialog: true, rejecting_nodes_in_dialog: null, allowed: true});
const refuses = record => {
  assert.equal(validDecision(record), false);
  assert.throws(() => encodeDecision(record), error => error.message === 'output-boundary');
};

test('only the closed primitive record leaves the encoder', () => {
  const value = clean();
  assert.deepEqual(JSON.parse(encodeDecision(value)), value);
});

test('unknown gates or ancestry cannot authorize', () => {
  for (const phase of ['render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing']) {
    refuses({...clean(phase), value_gate_rejected: null, shape_gate_rejected: null});
    refuses({...clean(phase), shape_gate_rejected: null});
    refuses({...clean(phase), all_nodes_in_dialog: null});
    refuses({...clean(phase), all_nodes_in_dialog: false});
  }
});

test('a true hit stays rejected and the unevaluated second gate stays unknown', () => {
  const denied = {...clean(), value_gate_rejected: true, shape_gate_rejected: null,
    rejecting_nodes_in_dialog: true, allowed: false};
  assert.deepEqual(JSON.parse(encodeDecision(denied)), denied);
  refuses({...denied, allowed: true});
  refuses({...denied, shape_gate_rejected: false});
  refuses({...denied, value_gate_rejected: null, shape_gate_rejected: true});
});

test('diagnostic projection cannot be promoted to successful rendering', () => {
  const value = {...clean(), phase: 'diagnose-dialog-only', allowed: false};
  assert.deepEqual(JSON.parse(encodeDecision(value)), value);
  refuses({...value, allowed: true});
  refuses({...value, phase: 'cleanup', allowed: true});
});

test('extra fields, non-booleans, and serialization hooks fail before output', () => {
  refuses({...clean(), node_text: 'unapproved synthetic field'});
  refuses({...clean(), all_nodes_in_dialog: 1});
  refuses({...clean(), shape_gate_rejected: 'unknown'});
  refuses({...clean(), phase: 'unapproved-phase'});
  refuses({...clean(), toJSON() { throw new Error('must not execute'); }});
  let invoked = false;
  const inherited = Object.assign(Object.create({toJSON() { invoked = true; }}), clean());
  refuses(inherited);
  assert.equal(invoked, false);
});

test('impossible membership and unstable getters cannot leak through serialization', () => {
  refuses({...clean(), value_gate_rejected: true, shape_gate_rejected: null,
    rejecting_nodes_in_dialog: false, allowed: false});
  const changing = clean();
  let reads = 0;
  Object.defineProperty(changing, 'phase', {enumerable: true, get() {
    return ++reads <= 2 ? 'render-nonzero' : 'unapproved-value';
  }});
  assert.throws(() => encodeDecision(changing), error => error.message === 'output-boundary');
});
