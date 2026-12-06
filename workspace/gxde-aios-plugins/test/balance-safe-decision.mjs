// Closed observational protocol: no payload, identifier, match value or text field.
export const decisionKeys = Object.freeze(['phase', 'value_gate_rejected', 'shape_gate_rejected',
  'all_nodes_in_dialog', 'rejecting_nodes_in_dialog', 'allowed']);
const phases = new Set(['setup', 'output-boundary', 'diagnose-render-nonzero', 'diagnose-dialog-only',
  'start-stock-host', 'start-shipping-qt', 'enable-real-balance-extension',
  'render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing',
  'negative-value', 'negative-shape', 'negative-unknown', 'cleanup']);
const renders = new Set(['render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing']);

export function validDecision(record) {
  try {
    if (!record || typeof record !== 'object' || Array.isArray(record)) return false;
    const prototype = Object.getPrototypeOf(record);
    if (prototype !== Object.prototype && prototype !== null) return false;
    const keys = Reflect.ownKeys(record);
    if (keys.length !== decisionKeys.length || !keys.every(key => decisionKeys.includes(key))) return false;
    if (typeof record.phase !== 'string' || !phases.has(record.phase) || typeof record.allowed !== 'boolean') return false;
    for (const key of decisionKeys.slice(1, -1)) {
      if (record[key] !== null && typeof record[key] !== 'boolean') return false;
    }
    const value = record.value_gate_rejected, shape = record.shape_gate_rejected;
    const membership = record.all_nodes_in_dialog, rejecting = record.rejecting_nodes_in_dialog;
    if (value !== false && shape !== null) return false;
    if (rejecting !== null && value !== true && shape !== true) return false;
    if (membership === true && rejecting === false) return false;
    return !record.allowed || (renders.has(record.phase) && value === false && shape === false
      && membership === true && rejecting === null);
  } catch { return false; }
}

export function encodeDecision(record) {
  try {
    if (!validDecision(record)) throw new Error();
    const safe = Object.fromEntries(decisionKeys.map(key => [key, record[key]]));
    if (!validDecision(safe)) throw new Error();
    return Buffer.from(JSON.stringify(safe) + '\n');
  } catch { throw new Error('output-boundary'); }
}
