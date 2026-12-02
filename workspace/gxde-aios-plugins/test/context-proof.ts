import { testNode } from './isolated-node.js';

/** Native diagnostics are private to the disposable child, including on failure. Return only its designated report. */
export async function contextProofOutput(script: URL, home: string, prefix: string, args: string[] = []): Promise<string> {
  let output: string;
  try { output = await testNode(script, home, args); }
  catch (error) {
    const marker = /^GXDE_CONTEXT_CHECK_FAILED ([a-zA-Z0-9_-]{1,48})$/m.exec(error instanceof Error ? error.message : '');
    throw new Error('Isolated DSH context proof failed' + (marker ? ': ' + marker[1] : '') + '; child diagnostics withheld');
  }
  const lines = output.split('\n').filter(line => line.startsWith(prefix));
  if (lines.length !== 1) throw new Error('Expected one sanitized DSH context report');
  return lines[0]!;
}
