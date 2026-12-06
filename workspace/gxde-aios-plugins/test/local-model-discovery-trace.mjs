// One trace per official discovery call; observe its own Undici request objects, never response content.
import { channel } from 'node:diagnostics_channel';
import { check } from './managed-host-lifecycle.mjs';
import { isReverseOwnerClass } from './local-decoder-owner.mjs';

const discoveryReasons = new Set(['NO_DISCOVERY', 'INVALID_DISCOVERY', 'DISCOVERY_UNSUPPORTED', 'DISCOVERY_FAILED', 'ABORTED', 'INVALID_CREDENTIAL']);
const refusalReasons = new Set(['decoder-origin-refused', 'decoder-connect-failed', 'decoder-route-refused',
  'decoder-guard-closed', 'decoder-socket-changed', 'decoder-peer-unproved', 'decoder-owner-check-unavailable',
  'decoder-not-original-process', 'decoder-socket-table-unavailable', 'decoder-peer-not-original',
  'invalid-decoder-socket-table', 'ambiguous-decoder-socket']);

function failureReason(error) {
  let reason = null;
  // The pinned adapter wraps fetch's error, which can wrap a guard refusal. Never walk an arbitrary cause graph.
  for (let depth = 0; error && depth < 3; depth++, error = error.cause) {
    const code = error.code;
    if (refusalReasons.has(code)) return code;
    if (discoveryReasons.has(code)) reason ??= code;
  }
  return reason;
}

function associatedPeerClass(error, observations) {
  if (!(observations instanceof WeakMap)) return;
  let category;
  // Require one exact delivered refusal in the complete, supported native cause chain.
  for (let depth = 0; error && depth < 3; depth++, error = error.cause) {
    const observed = observations.get(error);
    if (error.code === 'decoder-peer-not-original') {
      if (!isReverseOwnerClass(observed) || category !== undefined) return;
      category = observed;
    } else if (observed !== undefined) return;
  }
  if (!error) return category;
}

export class ModelDiscoveryTrace {
  #ownsRequestContext;
  #requests = new WeakSet();
  #status = null;
  #responses = 0;
  #sent = 0;
  #created = 0;
  #completed = 0;
  #transportErrors = 0;
  #admissions = 0;
  #refused = 0;
  #reason = null;
  #reverseOwnerClass;
  #modelCount = null;
  #matched = null;
  #deadline = false;
  #invalidJson = false;

  constructor(ownsRequestContext) {
    this.#ownsRequestContext = ownsRequestContext;
  }

  async run(host, origin, expectedModel, counters, apiKey) {
    const signal = AbortSignal.timeout(6000);
    let peerClass;
    const handlers = [
      ['undici:request:create', ({request}) => {
        if (!this.#ownsRequestContext() || request.method !== 'GET' || String(request.origin) !== origin || request.path !== '/v1/models') return;
        this.#requests.add(request); this.#created++;
      }],
      ['undici:client:sendHeaders', ({request}) => { if (this.#requests.has(request)) this.#sent++; }],
      ['undici:request:headers', ({request, response}) => {
        if (this.#requests.has(request) && Number.isInteger(response.statusCode) && response.statusCode >= 200 && response.statusCode <= 599) {
          this.#responses++; this.#status = response.statusCode;
        }
      }],
      ['undici:request:trailers', ({request}) => { if (this.#requests.has(request)) this.#completed++; }],
      ['undici:request:error', ({request}) => { if (this.#requests.has(request)) this.#transportErrors++; }],
    ];
    for (const [name, fn] of handlers) channel(name).subscribe(fn);
    try {
      // The adapter owns parsing and normalization. Do not make a second GET or parse its bytes again.
      const models = await host.ctx.get('llm').discoverModels('llm-pi-ai', {
        baseURL: origin + '/v1', api: 'openai-completions', apiKey,
      }, signal);
      this.#modelCount = models.length;
      this.#matched = models.some(model => model.id === expectedModel);
      check(counters.admitted === 1, 'metadata-admission-count-mismatch');
      check(this.#matched, 'verified-model-not-advertised');
    } catch (error) {
      this.#deadline = signal.aborted;
      this.#invalidJson = error?.code === 'DISCOVERY_FAILED' && error.cause instanceof SyntaxError;
      this.#reason = failureReason(error);
      if (this.#reason === 'decoder-peer-not-original') peerClass = associatedPeerClass(error, counters.peerRefusalClasses);
      throw error;
    } finally {
      this.#admissions = counters.admitted;
      this.#refused = counters.refused;
      // Only this invocation's connector counters can supplement its native failure reason.
      if (this.#refused > 0 && refusalReasons.has(counters.lastRefusal)) this.#reason = counters.lastRefusal;
      if (this.#reason === 'decoder-peer-not-original' && this.#refused > 0
        && isReverseOwnerClass(peerClass)) this.#reverseOwnerClass = peerClass;
      for (const [name, fn] of handlers) channel(name).unsubscribe(fn);
    }
  }

  snapshot() {
    const status = this.#created === 1 && this.#responses === 1 ? this.#status : null;
    let stage;
    if (this.#modelCount !== null) stage = this.#admissions !== 1 ? 'admission-count' : this.#matched ? 'model-matched' : 'model-not-advertised';
    else if (this.#created > 1 || this.#responses > 1) stage = 'multiple-requests';
    else if (status !== null && status >= 300) stage = 'http-refused';
    else if (status !== null && !this.#completed) stage = 'http-body-unconfirmed';
    else if (status !== null) stage = this.#invalidJson ? 'invalid-list-json' : 'list-not-returned';
    else if (!this.#admissions) stage = 'no-admission-observed';
    else if (!this.#sent) stage = 'no-http-send-observed';
    else stage = 'no-http-response-observed';
    return { stage, admitted: this.#admissions, requests: this.#created, sent: this.#sent,
      refused: this.#refused, reason: this.#reason,
      ...(this.#reverseOwnerClass === undefined ? undefined : { reverseOwnerClass: this.#reverseOwnerClass }),
      httpStatus: status, responses: this.#responses, completed: this.#completed, transportErrors: this.#transportErrors,
      deadlineReached: this.#deadline, modelCount: this.#modelCount, expectedModelMatched: this.#matched };
  }
}
