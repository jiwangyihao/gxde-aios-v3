// Legacy HTTP+SSE is explicit. Never probe another transport, endpoint or protocol on failure.
/** @param {string} value */
export function legacyEndpoint(value) {
  let url;
  try { url = new URL(value); } catch { /* Use the same bounded diagnostic for all invalid inputs. */ }
  if (!url || url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname) ||
      !url.port || url.username || url.password || url.search || url.hash) {
    throw new Error('Legacy MCP SSE requires an explicit loopback HTTP URL and port, without credentials, query or fragment.');
  }
  return url;
}

/** @param {string} url */
export function legacySsePatch(url) {
  return [{insert:[{id:'gxde-mcp-text-legacy', name:'@local/gxde-mcp-text/legacy-sse', disabled:true,
    config:{url:legacyEndpoint(url).href}}]}];
}
