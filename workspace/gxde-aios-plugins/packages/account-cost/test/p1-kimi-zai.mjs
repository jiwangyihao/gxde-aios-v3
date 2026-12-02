import assert from 'node:assert/strict';

// Hand-declared private routes: neither a vendor-looking model ID nor its display name grants reasoning support.
const kimiModel='kimi-k2.5',kimiName='Kimi K2.5',zaiModel='glm-4.7',zaiName='GLM-4.7';
export const accounts=[
  {key:'kimi-thinking',feature:'F072',provider:'p1-kimi-thinking',
    models:[{id:kimiModel,name:kimiName,contextWindow:65536,maxTokens:160,reasoningEfforts:{off:null,high:'high'}}],
    directory:[{id:kimiModel,display_name:kimiName,context_window:65536,max_output_tokens:160}],
    config:{compat:{thinkingFormat:'deepseek',supportsReasoningEffort:false,supportsDeveloperRole:false,supportsStore:false,maxTokensField:'max_tokens'}}},
  {key:'kimi-baseline',feature:'F072',provider:'p1-kimi-baseline',
    models:[{id:kimiModel,name:kimiName,contextWindow:65536,maxTokens:160,reasoningEfforts:false}],
    directory:[{id:kimiModel,display_name:kimiName,context_window:65536,max_output_tokens:160}],
    config:{compat:{thinkingFormat:'deepseek',supportsReasoningEffort:false,supportsDeveloperRole:false,supportsStore:false,maxTokensField:'max_tokens'}}},
  {key:'zai-scoped',feature:'F075',provider:'p1-zai-scoped',
    models:[{id:zaiModel,name:zaiName,contextWindow:98304,maxTokens:192,reasoningEfforts:{off:null,high:'high'}}],
    directory:[{id:zaiModel,display_name:zaiName,context_window:98304,max_output_tokens:192}],
    config:{compat:{thinkingFormat:'zai',supportsReasoningEffort:false,supportsDeveloperRole:false,supportsStore:false,maxTokensField:'max_tokens'}}},
];

function observeCatalog(e,a){
  const [model]=a.models,listing=e.listing(a.key),catalog=e.catalog(a.key);
  assert.deepEqual(listing.sent,a.directory);
  assert.equal(listing.adopted.length,1);
  const [adopted]=listing.adopted;
  assert.equal(adopted.id,model.id);assert.equal(adopted.name,model.name);
  assert.equal(adopted.contextWindowSize,model.contextWindow);assert.equal(adopted.maxTokens,model.maxTokens);
  assert.equal(catalog.length,1);
  const [native]=catalog;
  assert.equal(native.id,model.id);assert.equal(native.name,model.name);
  return {directory:listing,native};
}

function selection(a,effort){
  return {provider:a.provider,model:a.models[0].id,...(effort===undefined?{}:{reasoningEffort:effort})};
}

function assertDispatch(a,turn,effort,thinking){
  const [model]=a.models;
  assert.deepEqual(turn.selected,selection(a,effort));
  assert.equal(turn.route.accountId,a.key);assert.equal(turn.route.model,model.id);
  assert.equal(turn.route.scope.sessionId,turn.sessionId);
  assert.equal(turn.wire.accountId,a.key);assert.equal(turn.wire.model,model.id);
  assert.equal(turn.wire.path,'/'+a.key+'/v1/chat/completions');
  assert.equal(turn.wire.credentialMatched,true);assert.equal(turn.wire.requestCount,1);
  assert.equal(turn.session.header.config.provider,a.provider);assert.equal(turn.session.header.config.model,model.id);
  assert.equal(turn.session.header.config.reasoningEffort,effort);
  assert.equal(turn.session.context.provider,a.provider);assert.equal(turn.session.context.model,model.id);
  const params=turn.wire.params;
  assert.equal(params.max_tokens,model.maxTokens);
  for(const field of ['max_completion_tokens','reasoning_effort','reasoning','output_config','enable_thinking']){
    assert.equal(Object.hasOwn(params,field),false,'Unexpected wire field: '+field);
  }
  if(thinking===undefined)assert.equal(Object.hasOwn(params,'thinking'),false);
  else assert.deepEqual(params.thinking,thinking);
}

function assertReply(turn,thought=''){
  assert.equal(turn.session.terminal.kind,'completed');
  const content=turn.session.content;
  assert.equal(content.filter(b=>b.type==='text').map(b=>b.text).join(''),'P1 reply '+turn.requestId);
  assert.equal(content.filter(b=>b.type==='reasoning').map(b=>b.text).join(''),thought);
  assert.ok(content.every(b=>b.type==='text'||b.type==='reasoning'));
}

function assertRefusal(a,refusal,effort){
  assert.deepEqual(refusal.requested,selection(a,effort));
  assert.deepEqual(refusal.before,selection(a));assert.deepEqual(refusal.after,refusal.before);
  assert.equal(refusal.requestsAfter,refusal.requestsBefore);
  assert.equal(refusal.error.code,'session/model-unavailable');
  assert.ok(refusal.error.message.includes(effort),'The unavailable effort must be named in the native refusal');
}

export async function run(e){
  const [thinkingAccount,baselineAccount,zaiAccount]=accounts;
  const thinkingCatalog=observeCatalog(e,thinkingAccount),baselineCatalog=observeCatalog(e,baselineAccount),zaiCatalog=observeCatalog(e,zaiAccount);
  assert.equal(thinkingCatalog.native.id,baselineCatalog.native.id);
  assert.equal(thinkingCatalog.native.name,baselineCatalog.native.name);
  assert.deepEqual(thinkingCatalog.directory.sent,baselineCatalog.directory.sent);
  assert.deepEqual(thinkingCatalog.native.reasoning.efforts.map(x=>x.id),['off','high']);
  assert.equal(baselineCatalog.native.reasoning,undefined);
  assert.deepEqual(zaiCatalog.native.reasoning.efforts.map(x=>x.id),['off','high']);

  const kimiThought='Private Kimi thinking sample.';
  const kimiThinking=await e.turn(thinkingAccount.key,kimiModel,{effort:'high',thought:kimiThought});
  assertDispatch(thinkingAccount,kimiThinking,'high',{type:'enabled'});assertReply(kimiThinking,kimiThought);
  // The second account is exercised after a high-effort turn, so inherited selection/configuration cannot hide a leak.
  const kimiBaseline=await e.turn(baselineAccount.key,kimiModel,{});
  assertDispatch(baselineAccount,kimiBaseline,undefined,undefined);assertReply(kimiBaseline);
  const kimiRefused=await e.refuseEffort(baselineAccount.key,kimiModel,'high');
  assertRefusal(baselineAccount,kimiRefused,'high');
  const kimiOff=await e.turn(thinkingAccount.key,kimiModel,{effort:'off'});
  assertDispatch(thinkingAccount,kimiOff,'off',{type:'disabled'});assertReply(kimiOff);
  assert.notEqual(kimiThinking.sessionId,kimiBaseline.sessionId);assert.notEqual(kimiThinking.sessionId,kimiOff.sessionId);
  assert.notEqual(kimiThinking.wire.accountId,kimiBaseline.wire.accountId);

  const zaiThought='Private GLM thinking sample.';
  const zaiThinking=await e.turn(zaiAccount.key,zaiModel,{effort:'high',thought:zaiThought});
  assertDispatch(zaiAccount,zaiThinking,'high',{type:'enabled',clear_thinking:false});assertReply(zaiThinking,zaiThought);
  const zaiOff=await e.turn(zaiAccount.key,zaiModel,{effort:'off'});
  assertDispatch(zaiAccount,zaiOff,'off',{type:'disabled'});assertReply(zaiOff);
  const zaiRefused=await e.refuseEffort(zaiAccount.key,zaiModel,'max');
  assertRefusal(zaiAccount,zaiRefused,'max');

  const rejectedField='thinking';
  assert.equal(Object.hasOwn(zaiThinking.wire.params,rejectedField),true);
  const zaiRejected=await e.turn(zaiAccount.key,zaiModel,{effort:'high',rejectField:rejectedField});
  assertDispatch(zaiAccount,zaiRejected,'high',{type:'enabled',clear_thinking:false});
  assert.deepEqual(zaiRejected.wire.params,zaiThinking.wire.params);
  assert.equal(zaiRejected.wire.status,400);assert.equal(zaiRejected.wire.responseError.param,rejectedField);
  assert.ok(zaiRejected.wire.responseError.message.includes(rejectedField));
  assert.equal(zaiRejected.session.terminal.kind,'error');
  const terminalError=zaiRejected.session.terminal.error;
  assert.equal(terminalError.code,'INVALID_REQUEST');assert.equal(typeof terminalError.message,'string');
  assert.ok(terminalError.message.length>0);assert.deepEqual(zaiRejected.session.content,[]);
  const diagnostic={
    rejectedField,receiver:zaiRejected.wire.responseError,host:terminalError,
    fieldNamedByHost:terminalError.message.includes(rejectedField),
    receiverReasonPreserved:terminalError.message.includes(zaiRejected.wire.responseError.message),
  };
  assert.notEqual(zaiThinking.sessionId,zaiRejected.sessionId);assert.notEqual(zaiOff.sessionId,zaiRejected.sessionId);

  return {
    F072:{
      scope:{providerFamily:'Kimi',protocol:'openai-completions',transport:'authenticated private loopback only',
        accounts:[thinkingAccount.key,baselineAccount.key],nativeProviders:[thinkingAccount.provider,baselineAccount.provider],model:kimiModel,display:kimiName},
      acceptance:{sameDirectoryAndDisplay:true,accountScopedNativeReasoning:true,supportedEffortReachesWire:true,
        returnedReasoningAndReply:true,otherAccountOmitsThinking:true,unavailableEffortRefusedWithoutRequest:true,refusedSelectionUnchanged:true,explicitOffDisablesThinking:true},
      catalogs:{thinking:thinkingCatalog,baseline:baselineCatalog},
      cases:{thinking:kimiThinking,otherAccountBaseline:kimiBaseline,unavailableEffort:kimiRefused,explicitOff:kimiOff},
      limits:[
        'Both accounts advertise the same wire ID and display. Only explicit native per-account reasoning declarations permit the selector; /models labels do not grant thinking support.',
        'The configured high selector enables the Kimi-compatible thinking toggle; no graded reasoning budget or reasoning_effort field is claimed. The baseline omits thinking, whereas explicit off sends disabled.',
        'Only the shared real Host and owned loopback receivers are exercised. No commercial Kimi endpoint, credentials, live model availability, reasoning quality, Qt rendering or billing is verified.',
      ],
    },
    F075:{
      scope:{providerFamily:'Z.AI / GLM',protocol:'openai-completions',transport:'authenticated private loopback only',
        accountId:zaiAccount.key,nativeProvider:zaiAccount.provider,model:zaiModel,thinkingFormat:'zai'},
      acceptance:{scopedDirectoryAndNativeCatalog:true,enabledThinkingPreservesReasoning:true,explicitOffDisablesThinking:true,
        maxTokensFieldHonored:true,unsupportedEffortRefusedWithoutRequest:true,refusedSelectionUnchanged:true,
        sentFieldRejectionEndsInHostError:true,noExtraRequestOrSuccessfulFallback:true,namedWireFieldSurfaced:diagnostic.fieldNamedByHost},
      catalog:zaiCatalog,
      cases:{thinking:zaiThinking,explicitOff:zaiOff,unavailableEffort:zaiRefused,rejectedField:zaiRejected},
      rejectionComparison:diagnostic,
      limits:[
        'One fixed GLM-compatible route with explicit zai compatibility is covered, not every Z.AI service or model. Supported outbound fields are thinking.type, enabled thinking.clear_thinking=false and max_tokens; reasoning_effort is not advertised by this route.',
        diagnostic.fieldNamedByHost
          ? 'The Host terminal names the rejected thinking field; this observation is limited to this controlled HTTP 400 response.'
          : 'Gap: the receiver names the rejected thinking field, but the Host terminal does not. The native error and receiver reason are retained separately; field-level diagnostic propagation is not accepted.',
        diagnostic.receiverReasonPreserved
          ? 'The receiver reason appears in the native terminal message for this sample.'
          : 'The receiver reason is not preserved verbatim in the native terminal message; its actual code/message are reported instead of substituting the fixture error.',
        'Only the shared real Host and owned loopback receiver are exercised. No commercial Z.AI endpoint, credentials, account permissions, tool streaming, Qt rendering, model quality or billing is verified.',
      ],
    },
  };
}
