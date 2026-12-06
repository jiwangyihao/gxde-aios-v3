// One trace per official discovery call; observe its own Undici request objects, never response content.
import { AsyncLocalStorage } from 'node:async_hooks';
import { channel } from 'node:diagnostics_channel';
import { check } from './managed-host-lifecycle.mjs';

export class ModelDiscoveryTrace {
  #scope = new AsyncLocalStorage();
  #requests = new WeakSet();
  #status = null;
  #responses = 0;
  #sent = 0;
  #created = 0;
  #completed = 0;
  #transportErrors = 0;
  #admissions = 0;
  #modelCount = null;
  #matched = null;
  #deadline = false;
  #invalidJson = false;

  async run(host, origin, expectedModel, metadata, apiKey) {
    const before = metadata.admitted;
    const signal = AbortSignal.timeout(6000);
    const handlers = [
      ['undici:request:create', ({request}) => {
        if (this.#scope.getStore() !== this || request.method !== 'GET' || String(request.origin) !== origin || request.path !== '/v1/models') return;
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
      const models = await this.#scope.run(this, () => host.ctx.get('llm').discoverModels('llm-pi-ai', {
        baseURL: origin + '/v1', api: 'openai-completions', apiKey,
      }, signal));
      this.#modelCount = models.length;
      this.#matched = models.some(model => model.id === expectedModel);
      check(metadata.admitted === before + 1, 'metadata-admission-count-mismatch');
      check(this.#matched, 'verified-model-not-advertised');
    } catch (error) {
      this.#deadline = signal.aborted;
      this.#invalidJson = error?.code === 'DISCOVERY_FAILED' && error.cause instanceof SyntaxError;
      throw error;
    } finally {
      this.#admissions = metadata.admitted - before;
      for (const [name, fn] of handlers) channel(name).unsubscribe(fn);
      this.#scope.disable();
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
      httpStatus: status, responses: this.#responses, completed: this.#completed, transportErrors: this.#transportErrors,
      deadlineReached: this.#deadline, modelCount: this.#modelCount, expectedModelMatched: this.#matched };
  }
}
