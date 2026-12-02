// Test-only passive observations, preloaded in each real archive CLI process. No payloads or tokens are logged.
import { subscribe } from 'node:diagnostics_channel';
import { appendFileSync } from 'node:fs';
const counts = { sockets: 0, http: 0, fetch: 0, children: 0 };
for (const [channel, key] of [['net.client.socket','sockets'],['http.client.request.start','http'],['undici:request:create','fetch'],['child_process','children']]) {
  subscribe(channel, () => { counts[key]++; });
}
process.on('exit', () => appendFileSync(process.env.GXDE_ARCHIVE_TEST_AUDIT, JSON.stringify({pid:process.pid,...counts}) + '\n',{mode:0o600}));
