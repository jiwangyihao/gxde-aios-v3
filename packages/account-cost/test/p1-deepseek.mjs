import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const model='deepseek-v4-flash',display='DeepSeek shared private sample';
const pricing={currency:'EUR',source:'Explicit private DeepSeek test tariff per million tokens',input:125000,output:250000,cachedRead:62500,cachedWrite:31250};
const priceDescription='Directory quotation only: USD 900 / million input. Not a transaction or a local tariff.';
const directory=()=>({id:model,display_name:display,context_window:65536,max_output_tokens:8192,input_modalities:['text'],
  price_description:priceDescription,pricing:{currency:'USD',input:900,output:1800}});

export const accounts=[
  {key:'deepseek-native',feature:'F068',provider:'deepseek-official',driver:'deepseek',
    models:[{id:model,name:display,inputModalities:['text'],contextWindow:32768,maxTokens:257}],
    directory:[directory()],localModels:[{id:model,pricing}],
    config:{reasoningEffort:'low',retryPolicy:{mode:'normal',maxRetries:0},streamIdleTimeoutMs:8000}},
  {key:'deepseek-relay',feature:'F068',provider:'p1-deepseek-relay',
    models:[{id:model,name:display,input:['text'],contextWindow:32768,maxTokens:129,reasoningEfforts:{off:null,high:'high'}}],
    directory:[directory()],config:{compat:{thinkingFormat:'openai',supportsReasoningEffort:true},retryPolicy:{mode:'normal',maxRetries:0}}},
];

// Only the private provider boundary is synthetic. The real api-key plugin and native Messages
// parser own authentication, serialization, reasoning blocks, normalized usage and settlement.
export function respondDeepSeek(res,{id,model,reply,thought,usage}){
  res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
  const send=(type,fields={})=>res.write('event: '+type+'\ndata: '+JSON.stringify({type,...fields})+'\n\n');
  // Keep absent dimensions absent on the wire; do not disguise sparse usage as explicit zero.
  const {output_tokens,...startUsage}=usage??{};
  send('message_start',{message:{id,type:'message',role:'assistant',model,content:[],stop_reason:null,stop_sequence:null,usage:startUsage}});
  let index=0;
  const block=(content_block,delta)=>{
    send('content_block_start',{index,content_block});
    send('content_block_delta',{index,delta});
    send('content_block_stop',{index});index++;
  };
  if(thought!==undefined)block({type:'thinking',thinking:''},{type:'thinking_delta',thinking:thought});
  block({type:'text',text:''},{type:'text_delta',text:reply});
  send('message_delta',{delta:{stop_reason:'end_turn',stop_sequence:null},usage:output_tokens===undefined?{}:{output_tokens}});
  send('message_stop');res.end();
}

const completeUsage={input_tokens:18,output_tokens:7,cache_read_input_tokens:9,cache_creation_input_tokens:4,
  reasoning_tokens:3,cost:0.0125,currency:'USD'};
const sparseUsage={input_tokens:13,output_tokens:5,cache_read_input_tokens:2};
const relayUsage={prompt_tokens:31,completion_tokens:7,total_tokens:38,prompt_tokens_details:{cached_tokens:9,cache_write_tokens:4}};
const normalizedComplete={inputTokens:18,outputTokens:7,cacheReadTokens:9,cacheWriteTokens:4,totalTokens:38};
const normalizedSparse={inputTokens:13,outputTokens:5,cacheReadTokens:2,totalTokens:20};
const dimensions=['inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens','totalTokens','reasoningTokens'];

function binding(turn,account,effort){
  assert.equal(turn.route.accountId,account.key);assert.equal(turn.route.model,model);
  assert.equal(turn.route.scope.sessionId,turn.sessionId);
  assert.equal(turn.selected.provider,account.provider);assert.equal(turn.selected.model,model);assert.equal(turn.selected.reasoningEffort,effort);
  assert.equal(turn.wire.accountId,account.key);assert.equal(turn.wire.model,model);assert.equal(turn.wire.credentialMatched,true);
  assert.equal(turn.wire.path,'/'+account.key+'/v1/'+(account.driver==='deepseek'?'messages':'chat/completions'));
  assert.equal(turn.session.header.config.provider,account.provider);assert.equal(turn.session.header.config.model,model);
  assert.equal(turn.session.header.config.reasoningEffort,effort);
  assert.equal(turn.session.context.provider,account.provider);assert.equal(turn.session.context.model,model);
  assert.equal(turn.ledger.length,1);
  const [row]=turn.ledger;
  assert.equal(row.scope.sessionId,turn.sessionId);assert.equal(row.accountId,account.key);assert.equal(row.model,model);
  assert.equal(row.usageSource,'native-normalized');assert.equal(row.native.provider,account.provider);
  assert.equal(row.id,'native:'+row.native.seq);
  return row;
}

function nativeFields(turn,effort){
  assert.deepEqual(turn.wire.params.thinking,{type:effort==='off'?'disabled':'enabled'});
  if(effort==='off')assert.ok(!Object.hasOwn(turn.wire.params,'output_config'));
  else assert.deepEqual(turn.wire.params.output_config,{effort});
  assert.ok(!Object.hasOwn(turn.wire.params,'reasoning_effort'));
  assert.equal(turn.wire.params.max_tokens,accounts[0].models[0].maxTokens);
}

function completed(turn,account,effort,thought,usage,normalized){
  const row=binding(turn,account,effort);
  assert.equal(turn.session.terminal.kind,'completed');assert.equal(row.partial,false);
  assert.equal(row.native.eventType,'assistant/message');assert.deepEqual(turn.wire.usage,usage);
  assert.deepEqual(turn.session.content,[...(thought===undefined?[]:[{type:'reasoning',text:thought}]),{type:'text',text:'P1 reply '+turn.requestId}]);
  assert.deepEqual(row.usage,normalized);
  assert.equal(turn.summary.requests,1);assert.equal(turn.summary.partialRequests,0);
  for(const dimension of dimensions){
    const known=Object.hasOwn(normalized,dimension);
    assert.deepEqual(turn.summary.tokens[dimension],{knownSubtotal:known?normalized[dimension]:null,knownRequests:known?1:0,unknownRequests:known?0:1});
  }
  assert.equal(row.reported,null);assert.deepEqual(turn.summary.reported,{});assert.equal(turn.summary.unknownReportedRequests,1);
  assert.ok(!Object.hasOwn(row.usage,'reasoningTokens'),'Thinking text is not a measured reasoning-token count');
  return row;
}

function notPayable(turn){
  assert.equal(turn.ledger[0].estimate.amount,null);assert.deepEqual(turn.summary.estimated,{});assert.deepEqual(turn.summary.charged,{});
  assert.equal(turn.summary.unpricedRequests,1);assert.equal(turn.summary.unknownChargeRequests,1);
}

export async function run(e){
  const packageInfo=JSON.parse(readFileSync(new URL(import.meta.resolve('@deepseek-ai/dsh-llm-deepseek-api-key/package.json')),'utf8'));
  assert.equal(packageInfo.name,'@deepseek-ai/dsh-llm-deepseek-api-key');assert.equal(packageInfo.version,'0.2.2-rc.1');
  const [native,relay]=accounts,declared=structuredClone(accounts),discovery={};
  for(const account of accounts){
    const group=e.catalogGroup(account.key),catalog=group.models.find(row=>row.id===model),listing=e.listing(account.key);
    assert.ok(catalog);assert.equal(group.id,account.provider);
    assert.deepEqual(listing.sent,account.directory);
    const adopted=listing.adopted.find(row=>row.id===model);assert.ok(adopted);
    assert.equal(adopted.priceDescription,priceDescription);assert.equal(adopted.maxTokens,8192);
    if(account===native){
      assert.deepEqual(catalog.reasoning.efforts.map(row=>row.id),['off','low','high','max']);
      assert.equal(catalog.reasoning.defaultEffort,'low');assert.deepEqual(adopted.pricing,pricing);
    }else assert.equal(adopted.pricing,undefined,'A same-name directory quotation must not acquire the native account tariff');
    discovery[account.key]={providerGroup:group.id,catalog,listing};
  }

  const nativeThought='Private native Messages thought; distinct from the visible answer.';
  const high=await e.turn(native.key,model,{effort:'high',thought:nativeThought,usage:completeUsage});
  const highRow=completed(high,native,'high',nativeThought,completeUsage,normalizedComplete);nativeFields(high,'high');
  assert.equal(highRow.estimate.kind,'tariff-estimate');assert.equal(highRow.estimate.status,'priced');
  assert.equal(highRow.estimate.source,pricing.source);assert.equal(highRow.estimate.currency,'EUR');
  // Independently worked disjoint buckets: 18*.125 + 7*.25 + 9*.0625 + 4*.03125.
  assert.equal(highRow.estimate.amount,4.6875);assert.equal(highRow.estimate.knownSubtotal,4.6875);
  assert.deepEqual(highRow.estimate.missingDimensions,[]);assert.deepEqual(highRow.estimate.missingPrices,[]);
  assert.equal(high.wire.usage.cost,0.0125);assert.equal(high.wire.usage.currency,'USD');
  assert.notEqual(highRow.estimate.amount,high.wire.usage.cost);
  assert.deepEqual(high.summary.estimated,{EUR:{amount:4.6875,requests:1}});
  assert.deepEqual(high.summary.charged,{EUR:{amount:4.6875,reportedRequests:0,estimatedRequests:1}});
  assert.equal(high.summary.unknownChargeRequests,0);

  const off=await e.turn(native.key,model,{effort:'off',usage:sparseUsage});
  const offRow=completed(off,native,'off',undefined,sparseUsage,normalizedSparse);nativeFields(off,'off');
  assert.ok(!Object.hasOwn(off.wire.usage,'cost'));assert.ok(!Object.hasOwn(offRow.usage,'cacheWriteTokens'));
  assert.equal(offRow.estimate.status,'partial');assert.equal(offRow.estimate.source,pricing.source);assert.equal(offRow.estimate.currency,'EUR');
  assert.equal(offRow.estimate.knownSubtotal,3);assert.deepEqual(offRow.estimate.missingDimensions,['cacheWriteTokens']);
  assert.deepEqual(offRow.estimate.missingPrices,[]);notPayable(off);

  const relayThought='Private compatible relay thought; this is not the native DeepSeek driver.';
  const comparison=await e.turn(relay.key,model,{effort:'high',thought:relayThought,usage:relayUsage});
  const relayRow=completed(comparison,relay,'high',relayThought,relayUsage,normalizedComplete);
  assert.equal(comparison.wire.params.reasoning_effort,'high');
  assert.ok(!Object.hasOwn(comparison.wire.params,'thinking'));assert.ok(!Object.hasOwn(comparison.wire.params,'output_config'));
  assert.equal(relayRow.estimate.status,'unpriced');assert.equal(relayRow.estimate.currency,null);assert.equal(relayRow.estimate.knownSubtotal,null);
  assert.equal(relayRow.estimate.catalogUnavailable,'non-catalog-endpoint');assert.deepEqual(relayRow.estimate.missingDimensions,[]);
  assert.deepEqual(relayRow.estimate.missingPrices,['input','output','cachedRead','cachedWrite']);notPayable(comparison);
  assert.deepEqual(relayRow.usage,highRow.usage);assert.notEqual(relayRow.accountId,highRow.accountId);
  assert.notEqual(comparison.sessionId,high.sessionId);assert.notEqual(comparison.requestId,high.requestId);

  const refusal=await e.refuseEffort(native.key,model,'medium');
  assert.deepEqual(refusal.after,refusal.before);assert.equal(refusal.requestsAfter,refusal.requestsBefore);

  const rejected=await e.turn(native.key,model,{effort:'high',rejectField:'output_config'});
  const rejectedRow=binding(rejected,native,'high');nativeFields(rejected,'high');
  assert.equal(rejected.session.terminal.kind,'error');assert.equal(rejected.session.terminal.error.code,'INVALID_REQUEST');
  assert.deepEqual(rejected.session.content,[]);assert.equal(rejectedRow.partial,true);assert.equal(rejectedRow.native.eventType,'assistant/attempt');
  assert.deepEqual(rejectedRow.usage,{});assert.equal(rejectedRow.reported,null);assert.equal(rejectedRow.estimate.status,'unpriced');
  assert.equal(rejectedRow.estimate.knownSubtotal,null);assert.deepEqual(rejectedRow.estimate.missingDimensions,dimensions.slice(0,4));
  assert.equal(rejected.summary.requests,1);assert.equal(rejected.summary.partialRequests,1);
  assert.deepEqual(rejected.summary.reported,{});assert.equal(rejected.summary.unknownReportedRequests,1);notPayable(rejected);
  const fieldInTerminal=typeof rejected.session.terminal.error.message==='string' && rejected.session.terminal.error.message.includes('output_config');

  return {F068:{driver:{package:packageInfo.name,version:packageInfo.version,provider:native.provider,protocol:'native DeepSeek Messages'},
    declared,discovery,
    cases:{nativeHigh:{turn:high,sourceUsage:structuredClone(completeUsage),normalized:normalizedComplete,
      localEstimate:{perMillion:structuredClone(pricing),expectedAmount:4.6875},
      money:{responseClaim:{amount:0.0125,currency:'USD',source:'Private receiver usage.cost extension'},nativeReported:highRow.reported,
        status:'Response money is not carried by native TokenUsage; the charged summary is an estimate, not payment evidence.'}},
    nativeOffSparse:{turn:off,sourceUsage:structuredClone(sparseUsage),normalized:normalizedSparse,
      gap:'Cache-creation usage and provider money were not supplied; the EUR 3 known subtotal is not a complete estimate or a free response.'},
    compatibleSameModel:{turn:comparison,sourceUsage:structuredClone(relayUsage),normalized:normalizedComplete,
      gap:'Same model and normalized counts, but a different authenticated account/driver without a local tariff; directory pricing is not adopted as money.'},
    nativeRejectedField:{turn:rejected,rejectedField:'output_config',fieldInTerminal,
      attribution:fieldInTerminal?'The terminal error retains the rejected field.':'Gap: the received field was rejected, but the terminal error does not retain its name.'}},
    unavailableEffort:refusal,
    limits:[
      'One pinned real Host with private configured endpoints. Only provider replies and model directories are fixtures; the native api-key plugin is not pi-ai Anthropic or OpenAI.',
      'The native api-key plugin credential-gates its configured custom catalog; private /models discovery here is the account-cost directory, not native official-origin discovery.',
      'Native Messages maps four disjoint token buckets and derives totalTokens. It does not preserve reasoning_tokens, cost or currency; thought text cannot establish reasoning-token usage or money paid.',
      'Local EUR rates, directory USD copy, explicit response cost and absent cost remain separate evidence. No commercial price, balance, payment, official model capability or Qt rendering is verified.',
      'The compatible same-model route is an account-isolation comparison only, not native DeepSeek evidence. HTTP rejection and unavailable effort are scoped to the tested fields and profile.'
    ]}};
}
