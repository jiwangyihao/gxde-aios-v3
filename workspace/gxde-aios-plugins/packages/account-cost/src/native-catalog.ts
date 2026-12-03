import { AsyncLocalStorage } from 'node:async_hooks';
import type { StreamChunk } from '@deepseek-ai/dsh-llm';
import type { PiAiRequestHeaderContext } from '@deepseek-ai/dsh-llm-pi-ai';
import type { CatalogOrigin, Protocol } from './types.js';
import { catalogOrigin } from './catalog.js';
import { versioned } from './providers.js';

type Stream = AsyncIterable<StreamChunk>;
export interface EndpointEvidence {
  sessionId: string;
  provider: string;
  model: string;
  protocol: Protocol;
  origin?: CatalogOrigin;
  /** Exact normalized account root when a native provider label alone cannot own the usage. */
  accountBaseUrl?: string;
  verified?: boolean;
}

/** Bind provider observations to the originating lazy llm/stream, not just to a session id. */
export class NativeCatalogScope {
  readonly #current = new AsyncLocalStorage<EndpointEvidence | undefined>();

  stream(binding: EndpointEvidence | undefined, next: () => Stream): Stream {
    // Calls without any endpoint evidence do not need a per-chunk wrapper.
    if (!binding && !this.#current.getStore()) return next();
    const stream = this.#current.run(binding, next);
    return { [Symbol.asyncIterator]: () => this.#current.run(binding, () => {
      const it = stream[Symbol.asyncIterator]();
      // The consumer may iterate or cancel in another context. Set only our scope, not other plugins' AsyncLocalStorage.
      const advance = it.next.bind(it), close = it.return?.bind(it), fail = it.throw?.bind(it);
      return { next: (...args: [] | [unknown]) => this.#current.run(binding, advance, ...args),
        ...(close && { return: (value?: unknown) => this.#current.run(binding, close, value) }),
        ...(fail && { throw: (error?: unknown) => this.#current.run(binding, fail, error) }) };
    }) };
  }

  match({ sessionId, provider, model, purpose }: Pick<PiAiRequestHeaderContext, 'sessionId' | 'provider' | 'model' | 'purpose'>): EndpointEvidence | undefined {
    const binding = this.#current.getStore();
    return binding && purpose === undefined && binding.sessionId === sessionId && binding.provider === provider && binding.model === model ? binding : undefined;
  }

  observe(request: PiAiRequestHeaderContext): void {
    const binding = this.match(request);
    if (!binding || binding.verified === false) return; // A contradiction cannot be undone by a later callback.
    if (binding.accountBaseUrl !== undefined) {
      // The saved Gemini root may omit the discovery API version, but never the gateway tenant path.
      const actual = URL.parse(request.baseURL)?.href.replace(/\/+$/, '');
      binding.verified = actual === binding.accountBaseUrl || actual === versioned(binding.accountBaseUrl, 'v1beta');
    } else if (binding.origin) {
      binding.verified = catalogOrigin(binding.protocol, request.baseURL) === binding.origin;
    }
  }
}
