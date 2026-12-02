import assert from 'node:assert/strict';

// Both profiles have the same vendor/model labels. Only one has a disclosed catalog window and a local tariff.
const model='mistral-large-latest',display='Mistral Large';
const pricing={currency:'EUR',source:'Private P1 rate, per million tokens',input:125000,output:250000,cachedRead:62500,cachedWrite:31250};
const advertisedPrice='Directory reference only: USD 9 / million input. Not a transaction.';
export const accounts=[
  {key:'mistral-listed',feature:'F064',provider:'p1-mistral-listed',models:[{id:model,name:display,contextWindow:65536,maxTokens:113}],
    directory:[{id:model,name:display,max_context_length:98304,max_output_tokens:3072,price_description:advertisedPrice}],localModels:[{id:model,pricing}]},
  {key:'mistral-sparse',feature:'F064',provider:'p1-mistral-sparse',models:[{id:model,name:display,maxTokens:47}],
    directory:[{id:model,name:display,max_output_tokens:1536}]},
];
const usage={prompt_tokens:24,completion_tokens:6,total_tokens:30,prompt_tokens_details:{cached_tokens:8,cache_write_tokens:4}};
export async function run(e){
  const [priced,sparse]=accounts;
  const cases=[];
  for(const a of accounts){
    const listing=e.listing(a.key),catalog=e.catalog(a.key).find(m=>m.id===model);assert.ok(catalog);
    const [adopted]=listing.adopted;assert.equal(adopted.id,model);assert.equal(adopted.name,display);
    const view=await e.window(a.key,model),turn=await e.turn(a.key,model,{usage});
    assert.equal(turn.selected.provider,a.provider);assert.equal(turn.wire.model,model);assert.equal(turn.wire.accountId,a.key);
    assert.equal(turn.session.context.provider,a.provider);assert.equal(turn.session.context.model,model);
    assert.equal(turn.session.context.contextWindow,view.runtimeWindow);
    const caps=['max_tokens','max_completion_tokens'].filter(f=>Object.hasOwn(turn.wire.params,f));assert.equal(caps.length,1);
    assert.equal(turn.wire.params[caps[0]],a.models[0].maxTokens);assert.equal(adopted.maxTokens,a.directory[0].max_output_tokens);
    assert.notEqual(adopted.maxTokens,view.runtimeWindow);assert.equal(turn.session.terminal.kind,'completed');
    assert.equal(turn.ledger.length,1);const [row]=turn.ledger;assert.equal(row.model,model);assert.equal(row.accountId,a.key);
    assert.equal(row.reported,null);assert.ok(!Object.hasOwn(turn.wire.usage,'cost'));assert.deepEqual(turn.summary.reported,{});assert.equal(turn.summary.unknownReportedRequests,1);
    if(a===priced){
      assert.equal(view.catalogWindow,98304);assert.equal(view.knownWindow,65536);assert.equal(view.source,'profile');assert.equal(adopted.priceDescription,advertisedPrice);
      assert.deepEqual(adopted.pricing,pricing);assert.equal(row.estimate.kind,'tariff-estimate');assert.equal(row.estimate.status,'priced');
      assert.equal(row.estimate.source,pricing.source);assert.equal(row.estimate.amount,3.625);assert.equal(row.estimate.currency,'EUR');
      assert.deepEqual(turn.summary.charged,{EUR:{amount:3.625,reportedRequests:0,estimatedRequests:1}});
    }else{
      assert.equal(view.catalogWindow,null);assert.equal(view.knownWindow,null);assert.equal(view.source,'adapter-only');assert.ok(view.runtimeWindow>0);
      assert.equal(adopted.pricing,undefined);assert.equal(adopted.priceDescription,undefined);assert.equal(row.estimate.catalogUnavailable,'non-catalog-endpoint');
      assert.equal(row.estimate.amount,null);assert.equal(turn.summary.unknownChargeRequests,1);assert.deepEqual(turn.summary.charged,{});
    }
    cases.push({accountId:a.key,observedCatalog:catalog,directory:listing,window:view,turn});
  }
  assert.notEqual(cases[0].turn.sessionId,cases[1].turn.sessionId);assert.notEqual(priced.provider,sparse.provider);
  return {F064:{cases,limits:'Authenticated private compatible routes. The /models window and output ceiling, the host configuration and dispatch budget, a directory price description, a user tariff and a paid transaction are separate facts. An adapter fallback is not vendor disclosure. Neither receiver disclosed paid money. No official Mistral service, alias resolution, commercial capacity or real price verified.'}};
}
