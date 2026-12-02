import { AsyncLocalStorage } from 'node:async_hooks';
import type { StreamChunk } from '@deepseek-ai/dsh-llm';
import type { PiAiRequestHeaderContext } from '@deepseek-ai/dsh-llm-pi-ai';
import type { CatalogOrigin, Protocol } from './types.js';
import { catalogOrigin } from './catalog.js';

type Stream = AsyncIterable<StreamChunk>;
export interface EndpointEvidence {
  sessionId: string;
  provider: string;
  model: string;
  protocol: Protocol;
  origin: CatalogOrigin;
  verified?: boolean;
}

/** The public pi-ai header hook has routing metadata, but no attempt ID. Bind it to the exact lazy llm/stream call. */
export class NativeCatalogScope {
  readonly #current = new AsyncLocalStorage<EndpointEvidence | undefined>();

  stream(binding: EndpointEvidence | undefined, next: () => Stream): Stream {
    // Neither the ordinary plugin path nor a non-catalog account pays a per-chunk wrapper cost.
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

  observe({ sessionId, provider, model, purpose, baseURL }: PiAiRequestHeaderContext): void {
    const binding = this.#current.getStore();
    if (!binding || purpose !== undefined || sessionId !== binding.sessionId || provider !== binding.provider || model !== binding.model) return;
    // A contradictory endpoint during this call vetoes the default even if a later callback looks official.
    binding.verified = binding.verified !== false && catalogOrigin(binding.protocol, baseURL) === binding.origin;
  }
}
