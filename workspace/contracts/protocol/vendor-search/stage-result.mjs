// A zero process status alone is not an acceptance receipt. Use the same predicate in the producer and its caller.
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { cases as exaCases } from './exa/cases.mjs';

export function checkStageResult(stage, report, pplCases) {
  const exa = row => ({query:row.query, provider:'exa', ...row.expected});
  const ppl = row => ({query:row.id, provider:'perplexity', result:row.expected, error:row.expectedError});
  let plan;
  switch (stage) {
    case 'F093': plan = exaCases.map(exa); break;
    case 'F094': plan = pplCases.map(ppl); break;
    case 'F095': plan = [exa(exaCases.find(r => r.query === 'exa-429-json')), exa(exaCases.find(r => r.query === 'exa-empty')),
      ppl(pplCases[0]), ppl(pplCases.find(r => r.id === 'http-401'))]; break;
    case 'F095-cold': plan = [{query:'not-authorized', provider:'perplexity', error:{code:'WEB_PROVIDER_CONFIGURED_UNAVAILABLE'}},
      exa(exaCases.find(r => r.query === 'exa-429-json')), exa(exaCases[0])]; break;
    default: throw new Error('Unknown search stage');
  }
  if (report.stage !== stage || report.failure || report.checksComplete !== true || report.hostStopped !== true ||
      report.receiversClosed !== true || report.unexpected.length !== 0 || report.modelStreams !== 0 ||
      !plan.length || report.calls.length !== plan.length) {
    throw new Error('Incomplete search stage');
  }
  for (const [i, expected] of plan.entries()) {
    const {query, provider, toolResultEvents, returned, presentation} = report.calls[i];
    if (query !== expected.query || provider !== expected.provider || toolResultEvents !== 1) throw new Error('Wrong tool observation');
    if (expected.error) {
      if (returned.isError !== true || returned.error?.code !== expected.error.code || returned.value !== undefined ||
          presentation !== null || (expected.error.message !== undefined && returned.error.message !== expected.error.message)) {
        throw new Error('Missing or incorrect native error');
      }
    } else if (returned.isError !== false || !isDeepStrictEqual(returned.value, expected.result) || presentation?.card !== 'web' ||
               presentation.answer !== expected.result.content || !isDeepStrictEqual(presentation.sources, expected.result.sources)) {
      throw new Error('Missing or incorrect native result/card');
    }
  }
  const remaining = new Map(report.calls.map(c => [c.id, c.provider]));
  if (remaining.size !== plan.length) throw new Error('Duplicate tool call');
  if (stage === 'F095-cold') remaining.delete(report.calls[0].id); // A missing key must make no request.
  const counts = { exa: 0, perplexity: 0, other: 0 };
  for (const hit of report.http) {
    if ((hit.provider !== 'exa' && hit.provider !== 'perplexity') || remaining.get(hit.callId) !== hit.provider ||
        hit.credentialMatched !== true || hit.method !== 'POST') throw new Error('Unmatched search traffic');
    remaining.delete(hit.callId);
    counts[hit.provider]++;
  }
  if (remaining.size || Object.keys(counts).some(p => report.afterShutdown[p] !== counts[p])) throw new Error('Incomplete drained traffic');
  if (stage === 'F094' && (report.preAborted?.code !== 'WEB_ABORTED' || report.preAborted.httpRequests !== 0)) throw new Error('Missing abort check');
  if (stage === 'F095' && (report.unauthenticatedWrite?.httpStatus !== 401 || report.unauthenticatedWrite.revisionUnchanged !== true)) throw new Error('Missing settings rejection');
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  try {
    const report = JSON.parse(await readFile(process.argv[3], 'utf8'));
    const bytes = await readFile(new URL('./perplexity/fixtures.json', import.meta.url), 'utf8');
    const { cases } = JSON.parse(bytes.replaceAll('$CITATION_ORIGIN', report.citationSentinel ?? ''));
    checkStageResult(process.argv[2], report, cases);
  } catch {
    console.error('Search verification did not produce a complete passing stage report');
    process.exitCode = 1;
  }
}
