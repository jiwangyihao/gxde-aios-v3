// Exercise the installed decoder, not a copy of its parser. This fetch serves only the local test response.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';
import test from 'node:test';
import {pathToFileURL} from 'node:url';
import {lookupQwenCloudRate} from '../../packages/workspace/src/rates/qwencloud.mjs';

const modules = process.env.GXDE_NATIVE_USAGE_NODE_MODULES;
const {stream} = await import(modules ? pathToFileURL(join(modules,'@earendil-works/pi-ai/dist/api/openai-completions.js')).href : '@earendil-works/pi-ai/api/openai-completions');
const origin = 'https://maas.qwencloudapi.com', modelId = 'qwen3.7-plus';
const route = {origin, model:modelId, at:Date.parse('2026-12-11T03:41:14.103Z')};
const model = {id:modelId, name:modelId, api:'openai-completions', provider:'qwencloud-standard', baseUrl:origin+'/compatible-mode/v1',
  input:['text'], reasoning:false, contextWindow:1_000_000, maxTokens:64, cost:{input:0,output:0,cacheRead:0,cacheWrite:0}};
const context = {messages:[{role:'user',content:'Owned parser sample.',timestamp:1}]};
async function decode(details, extra = {}) {
  let requests = 0;
  const fetch = async url => {
    assert.equal(String(url), origin+'/compatible-mode/v1/chat/completions'); requests++;
    const chunk = {id:'owned',created:1,object:'chat.completion.chunk',model:modelId,
      choices:[{index:0,delta:{role:'assistant',content:'Example.'},finish_reason:'stop'}],
      usage:{prompt_tokens:257001,completion_tokens:9,total_tokens:257010,prompt_tokens_details:details,...extra}};
    return new Response('data: '+JSON.stringify(chunk)+'\n\ndata: [DONE]\n\n',{headers:{'content-type':'text/event-stream'}});
  };
  const answer = await stream(model, context, {apiKey:randomUUID(),fetch,maxRetries:0}).result();
  assert.equal(requests,1);assert.equal(answer.stopReason,'stop',answer.errorMessage);
  const v=answer.usage, usage={inputTokens:v.input,outputTokens:v.output,cacheReadTokens:v.cacheRead,cacheWriteTokens:v.cacheWrite,
    missingTokens:v.missingTokens,qwenCacheMode:v.qwenCacheMode};
  return {v,rate:lookupQwenCloudRate(route,usage,'global')};
}

test('actual OpenAI streaming decoder preserves documented cache creation aliases and mode before choosing a regional tier', async () => {
  const {v,rate}=await decode({cached_tokens:2000,cache_type:'ephemeral',cache_creation_input_tokens:3000,cache_write_tokens:3000});
  assert.deepEqual([v.input,v.output,v.cacheRead,v.cacheWrite,v.totalTokens,v.qwenCacheMode],[252001,9,2000,3000,257010,'explicit']);
  assert.equal(v.reportedCost,undefined);
  assert.deepEqual([rate.input,rate.output,rate.cachedRead,rate.cachedWrite],[0.826,3.301,0.083,1.032]);
  const justNative=await decode({cached_tokens:0,cache_type:'ephemeral',cache_creation_input_tokens:3000});
  assert.equal(justNative.v.cacheWrite,3000);assert.equal(justNative.v.input,254001);
  const implicit=await decode({cached_tokens:2000});assert.equal(implicit.v.qwenCacheMode,'implicit');assert.equal(implicit.rate.cachedRead,0.166);
});

test('a missing cache split, contradictory aliases or unrecognized mode cannot produce a regional charge', async () => {
  const missing=await decode(undefined);assert.equal(missing.v.missingTokens.cache,true);assert.equal(missing.rate,undefined);
  const conflict=await decode({cached_tokens:1,cache_write_tokens:2,cache_creation_input_tokens:3});
  assert.equal(conflict.v.missingTokens.cache,true);assert.equal(conflict.rate,undefined);
  const unknown=await decode({cached_tokens:1024,cache_type:'unrecognized'});assert.equal(unknown.rate,undefined);
  const incompatible=await decode({cached_tokens:300000});assert.equal(incompatible.v.missingTokens.cache,true);assert.equal(incompatible.rate,undefined);
});
