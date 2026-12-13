// Observe the installed command's own session and model events. No prompt writer.
import {appendFileSync} from 'node:fs';

export const name = 'f113-argument-activity';
export function apply(ctx) {
  const record = event => appendFileSync('/private/result/activity.jsonl',
    JSON.stringify({event, pid: process.pid}) + '\n', {mode: 0o600});
  record('mounted');
  ctx.on('session/created', () => { record('session'); }, {global: true});
  ctx.on('llm/stream', (_request, next) => {
    record('stream');
    return next();
  }, {global: true});
}
