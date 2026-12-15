// Standalone consumer: node examples/mcp-text-host.mjs identity [limits ...]
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { pathToFileURL } from 'node:url';
import { stdioPatch } from './mcp-text/configure.mjs';

// Only launch the adjacent read-only example. No DSH profile, tool registry or model.
export async function openTextHost() {
  const [{ insert: [{ config }] }] = stdioPatch();
  const { command, args, cwd, toolCallTimeoutMs: timeout } = config;
  const client = new Client({ name: 'gxde-text-host', version: '1.0.0' }, {
    capabilities: {}, versionNegotiation: { mode: 'legacy' },
  });
  try {
    await client.connect(new StdioClientTransport({ command, args, cwd }), { timeout });
    const server = client.getServerVersion();
    const { tools } = await client.listTools({}, { timeout });
    const tool = tools.find(item => item.name === 'describe');
    if (server?.name !== 'gxde-mcp-text' || !tool?.annotations?.readOnlyHint) {
      throw new Error('The local MCP text example did not offer read-only describe');
    }
    return {
      server,
      async describe(input, signal) {
        const result = await client.callTool({ name: tool.name, arguments: input },
          { signal, timeout, toolDefinition: tool });
        if (result.isError || result.content.length !== 1 || result.content[0].type !== 'text') {
          throw new Error('Expected a single text result from describe');
        }
        return result.content[0].text;
      },
      close: () => client.close(),
    };
  } catch (error) {
    await client.close();
    throw error;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const topics = process.argv.slice(2);
  if (!topics.length) {
    process.stderr.write('Usage: node mcp-text-host.mjs identity|limits [identity|limits ...]\n');
    process.exitCode = 2;
  } else {
    const host = await openTextHost();
    try {
      for (const topic of topics) console.log(await host.describe({ topic }));
    } catch (error) {
      process.stderr.write(`describe: ${error.message}\n`);
      process.exitCode = 1;
    } finally {
      await host.close();
    }
  }
}
