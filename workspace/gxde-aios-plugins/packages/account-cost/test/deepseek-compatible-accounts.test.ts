import {expect,test} from 'bun:test';
import {createHash} from 'node:crypto';
import {mkdir,mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

const digest=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
test('F068: concurrent same-model DeepSeek-compatible accounts retain their own reasoning, usage and price source',async()=>{
  const temp=await mkdtemp(join(tmpdir(),'gxde-f068-')),home=join(temp,'home');
  try{
    const out=process.env.GXDE_F068_EVIDENCE_DIR?join(resolve(process.env.GXDE_F068_EVIDENCE_DIR),'native'):join(temp,'native');
    await mkdir(home,{mode:0o700});await mkdir(out,{mode:0o700});const prefix='GXDE_F068_RECEIPT ';
    const line=await contextProofOutput(new URL('./deepseek-compatible-accounts-host.mjs',import.meta.url),home,prefix,[out]);
    const original=await readFile(join(out,'observations.json'));expect(digest(original)).toBe(line.slice(prefix.length));
    const p=JSON.parse(original.toString('utf8')),{estimated:a,reported:b,missing:m}=p.cases;
    // Both requests selected high; the per-account outbound spelling, cap and destination differ.
    const readWire=async(record:typeof a)=>{const bytes=await readFile(join(out,record.wire.inputFile));expect(digest(bytes)).toBe(record.wire.inputSha256);
      const response=await readFile(join(out,record.wire.outputFile));expect(digest(response)).toBe(record.wire.outputSha256);return JSON.parse(bytes.toString('utf8'));};
    const [aw,bw,mw]=await Promise.all([readWire(a),readWire(b),readWire(m)]);
    expect([aw.model,bw.model,mw.model]).toEqual([p.model,p.model,p.model]);
    expect([a.selected.reasoningEffort,b.selected.reasoningEffort,m.selected.reasoningEffort]).toEqual(['high','high','off']);
    expect([aw.thinking,bw.thinking,mw.thinking]).toEqual([{type:'enabled'},{type:'enabled'},{type:'disabled'}]);
    expect([aw.reasoning_effort,bw.reasoning_effort]).toEqual(['high','low']);expect(Object.hasOwn(mw,'reasoning_effort')).toBe(false);
    expect([aw.max_tokens,bw.max_tokens,mw.max_tokens]).toEqual([131,179,131]);expect(a.wire.port).not.toBe(b.wire.port);
    expect(a.scope.sessionId).toBe(m.scope.sessionId);expect(a.scope.workspaceId).not.toBe(b.scope.workspaceId);expect(a.scope.sessionId).not.toBe(b.scope.sessionId);
    expect(p.beforeRelease.a).toEqual([]);expect(p.beforeRelease.b).toEqual([b.row]);
    const owner=Object.values(p.cases) as (typeof a)[];for(const r of owner){expect(r.wire.account).toBe(r.row.accountId);expect(r.native.terminal.kind).toBe('completed');}
    const countsA={inputTokens:23,outputTokens:9,cacheReadTokens:11,cacheWriteTokens:3,totalTokens:46};
    const countsB={inputTokens:14,outputTokens:6,cacheReadTokens:8,cacheWriteTokens:2,totalTokens:30};
    expect(a.row.usage).toEqual(countsA);expect(b.row.usage).toEqual(countsB);
    expect(a.decodedProviderReceipt).toEqual({usage:{...countsA,reasoningTokens:4},reported:null});
    expect(b.decodedProviderReceipt).toEqual({usage:{...countsB,reasoningTokens:2},reported:{amount:0.1875,currency:'USD'}});
    // CAD per million: 23*31250 + 9*125000 + 11*15625 + 3*62500 = 2203125. Total/reasoning are not extra buckets.
    expect(a.row.estimate).toMatchObject({status:'priced',currency:'CAD',amount:2.203125,source:p.catalogs.a.adopted.pricing.source});
    expect(a.effectiveCharge).toEqual({source:'estimated',currency:'CAD',amount:2.203125});
    expect(b.row.estimate).toMatchObject({status:'unpriced',currency:null,amount:null,catalogUnavailable:'non-catalog-endpoint'});
    expect(b.row.estimate.source).toBeUndefined();expect(b.row.reported).toBeNull();expect(b.effectiveCharge).toBeNull();
    expect(m.sourceUsage).toBeNull();expect(m.decodedProviderReceipt).toBeNull();expect(m.row.usage).toEqual({});expect(m.row.reported).toBeNull();
    expect(m.row.estimate).toMatchObject({status:'unpriced',currency:'CAD',amount:null,knownSubtotal:null});expect(m.effectiveCharge).toBeNull();
    expect(p.summaries.a).toMatchObject({requests:2,reported:{},unknownReportedRequests:2,unknownChargeRequests:1,unpricedRequests:1});
    expect(p.summaries.a.estimated).toEqual({CAD:{amount:2.203125,requests:1}});
    expect(p.summaries.a.charged).toEqual({CAD:{amount:2.203125,reportedRequests:0,estimatedRequests:1}});
    expect(p.summaries.b).toMatchObject({requests:1,unknownReportedRequests:1,unknownChargeRequests:1,unpricedRequests:1});
    expect([p.summaries.a.reported,p.summaries.b.reported,p.summaries.b.charged,p.summaries.b.estimated]).toEqual([{},{},{},{}]);
    expect(p.summaries.a.tokens.inputTokens).toEqual({knownSubtotal:23,knownRequests:1,unknownRequests:1});
    expect(p.summaries.b.tokens.inputTokens).toEqual({knownSubtotal:14,knownRequests:1,unknownRequests:0});
    expect([p.received.a.modelPosts,p.received.b.modelPosts,p.blocked]).toEqual([2,1,0]);
  }finally{await rm(temp,{recursive:true,force:true});}
},30000);
