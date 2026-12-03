import {expect,test} from 'bun:test';
import {createHash} from 'node:crypto';
import {mkdir,mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
const model='mistral-large-4', older='mistral-large-2512';

test('F064: Mistral model window and quote have independent account, origin and date evidence',async()=>{
  const tmp=await mkdtemp(join(tmpdir(),'gxde-f064-')),home=join(tmp,'home');
  const out=process.env.GXDE_F064_EVIDENCE_DIR?join(resolve(process.env.GXDE_F064_EVIDENCE_DIR),'native'):join(tmp,'native');
  try {
    await mkdir(home,{mode:0o700});await mkdir(out,{mode:0o700});
    const prefix='GXDE_F064_WINDOW_PRICE ',line=await contextProofOutput(new URL('./mistral-window-price-host.mjs',import.meta.url),home,prefix,[out]);
    const bytes=await readFile(join(out,'observations.json'));expect(hash(bytes)).toBe(line.slice(prefix.length));
    const {installed,cases,olderWindow,reference:r,blocked}=JSON.parse(bytes.toString()),a=cases.window,b=cases.price;
    expect(a.scope.sessionId).not.toBe(b.scope.sessionId);expect(a.receiver.port).not.toBe(b.receiver.port);
    expect(a.window).toMatchObject({model,catalogWindow:122880,inheritedWindow:81920,runtimeWindow:81920,knownWindow:81920,source:'profile'});
    expect(b.window).toMatchObject({model,catalogWindow:null,inheritedWindow:null,runtimeWindow:50000,knownWindow:null,source:'adapter-only'});
    expect([a.projectedBudget,b.projectedBudget]).toEqual([81920,50000]);
    // Pinned installed catalog metadata, not a disclosure of these accounts' commercial capacity.
    expect(installed[model].contextWindow).toBe(1048576);expect(installed[older].contextWindow).toBe(262144);
    expect(olderWindow).toMatchObject({model:older,catalogWindow:null,inheritedWindow:null,runtimeWindow:262144,knownWindow:null,source:'adapter-only'});
    for(const [c,cap] of [[a,97],[b,151]]){
      const raw=await readFile(join(out,c.receiver.input.file));expect(hash(raw)).toBe(c.receiver.input.sha256);
      const body=JSON.parse(raw.toString());expect(body.model).toBe(model);expect(body.max_tokens).toBe(cap);
      expect(c.item.reported).toBeNull();expect(c.terminal.kind).toBe('completed');expect(c.summary.reported).toEqual({});
    }
    expect(a.item.estimate).toMatchObject({status:'unpriced',amount:null,currency:null,catalogUnavailable:'non-catalog-endpoint'});
    expect(a.summary.charged).toEqual({});expect(a.summary.unknownChargeRequests).toBe(1);
    expect(b.adopted[0].pricing).toEqual({currency:'CAD',source:'Owned price-only account, local CAD per million tokens',input:12,output:48,cachedRead:3,cachedWrite:6});
    expect(b.item.estimate).toMatchObject({status:'priced',currency:'CAD',source:b.adopted[0].pricing.source});
    expect(b.item.estimate.amount).toBeCloseTo((36*12+15*48+20*3+4*6)/1_000_000,12);
    expect(b.summary.charged.CAD).toEqual({amount:b.item.estimate.amount,reportedRequests:0,estimatedRequests:1});
    // Canonical origin, same wire usage, fixed historical date. This is a quote; it is not another dispatch or bill.
    expect(r.window).toMatchObject({knownWindow:null,runtimeWindow:null,catalogWindow:null,source:'unknown'});
    expect(r.historical.catalog).toMatchObject({origin:'https://api.mistral.ai',via:'configured-account',perTokens:1_000_000,
      fromInclusive:Date.parse('2026-12-01T13:27:40Z'),untilExclusive:Date.parse('2026-12-03T00:00:00Z'),input:0.7,cachedRead:0.07,output:2.1});
    expect(r.historical).toMatchObject({status:'priced',currency:'USD',source:'https://docs.mistral.ai/inference/pricing?currency=usd'});
    expect(r.historical.amount).toBeCloseTo((40*0.7+15*2.1+20*0.07)/1_000_000,12);
    expect(r.writeNotQuoted).toMatchObject({status:'partial',currency:'USD',amount:null,missingPrices:['cachedWrite']});
    expect(r.writeNotQuoted.knownSubtotal).toBeCloseTo((36*0.7+15*2.1+20*0.07)/1_000_000,12);
    for(const quote of [r.otherModel,r.afterEvidence])expect(quote).toMatchObject({amount:null,catalogUnavailable:'no-covered-rate'});
    expect(r.sameInputPrivate).toMatchObject({amount:null,catalogUnavailable:'non-catalog-endpoint'});
    expect(r.ledgerUnchanged).toBe(true);expect(blocked).toBe(0);
  }finally{await rm(tmp,{recursive:true,force:true});}
},30000);
