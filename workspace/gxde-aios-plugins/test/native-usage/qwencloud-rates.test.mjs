import assert from 'node:assert/strict';
import test from 'node:test';
import {lookupQwenCloudRate} from '../../packages/workspace/src/rates/qwencloud.mjs';

const cn = 'https://maas.qianwenaiapi.com', sg = 'https://maas.qwencloudapi.com';
const at = Date.parse('2026-12-11T03:41:14.103Z');
const until = Date.parse('2026-12-12T00:00:00Z');
const model = 'qwen3.7-plus';
const usage = (input, extra = {}) => ({inputTokens:input, outputTokens:2, cacheReadTokens:0, ...extra});
const lookup = (origin, scope, u, more = {}) => lookupQwenCloudRate({origin, model, at, ...more}, u, scope);

test('only the matching regional list, workspace scope and observation interval can price a request', () => {
  for (const [origin, scope, currency, prices] of [[cn, undefined, 'CNY', [2,8,6,24]],
    [sg, 'international', 'USD', [0.4,1.6,1.2,4.8]], [sg, 'global', 'USD', [0.276,1.101,0.826,3.301]]]) {
    for (const [n, offset] of [[1,0],[256000,0],[256001,2],[1000000,2]]) {
      const r = lookup(origin, scope, usage(n));
      assert.deepEqual([r.currency,r.perTokens,r.input,r.output,r.origin], [currency,1000000,prices[offset],prices[offset+1],origin]);
      assert.equal(r.reviewedAt, at); assert.equal(r.effectiveTo, until);
    }
    assert.equal(lookup(origin, scope, usage(8), {at:at-1}), undefined);
    assert.ok(lookup(origin, scope, usage(8), {at:until-1}));
    for (const x of [until, until+1, NaN]) assert.equal(lookup(origin, scope, usage(8), {at:x}), undefined);
    for (const n of [0,1000001,-1,0.5]) assert.equal(lookup(origin, scope, usage(n)), undefined);
  }
  for (const scope of [undefined, 'default', 'new-scope', 'toString']) assert.equal(lookup(sg, scope, usage(8)), undefined);
  assert.equal(lookup(cn, 'global', usage(8)), undefined);
  for (const origin of [sg+'/compatible-mode/v1', 'https://token-plan.maas.qwencloudapi.com', 'http://maas.qianwenaiapi.com', 'https://maas.qwencloudapi.com.invalid'])
    assert.equal(lookup(origin, 'international', usage(8)), undefined);
  for (const id of ['qwen3.8-flash','qwen3.7-plus-latest','qwen-plus','qwen3.7-plus-2026-05-26'])
    assert.equal(lookup(cn, undefined, usage(8), {model:id}), undefined);
});

test('account for all prompt tokens once; distinguish implicit hits, explicit hits and creates', () => {
  const base = {cacheReadTokens:2000, cacheWriteTokens:0};
  const implicit = lookup(sg,'global',usage(254000,{...base,qwenCacheMode:'implicit'}));
  assert.deepEqual([implicit.input,implicit.cachedRead,implicit.cachedWrite],[0.276,0.056,undefined]);
  const explicit = lookup(sg,'global',usage(254000,{...base,cacheWriteTokens:1,qwenCacheMode:'explicit'}));
  assert.deepEqual([explicit.input,explicit.output,explicit.cachedRead,explicit.cachedWrite],[0.826,3.301,0.083,1.032]);
  const cnExplicit = lookup(cn,undefined,usage(2000,{...base,cacheWriteTokens:1200,qwenCacheMode:'explicit'}));
  assert.deepEqual([cnExplicit.cachedRead,cnExplicit.cachedWrite],[0.2,2.5]);
  assert.equal(lookup(cn,undefined,usage(2000,base)),undefined);
  assert.equal(lookup(cn,undefined,usage(2000,{...base,cacheWriteTokens:1,qwenCacheMode:'implicit'})),undefined);
  assert.equal(lookup(cn,undefined,{inputTokens:2000,outputTokens:2}),undefined);
  assert.ok(lookup(cn,undefined,{inputTokens:1023,outputTokens:2}));
  for (const key of ['input','output','cache']) assert.equal(lookup(cn,undefined,usage(2000,{missingTokens:{[key]:true}})),undefined);
  assert.equal(lookup(cn,undefined,usage(900000,{cacheReadTokens:100001,qwenCacheMode:'explicit'})),undefined);
  assert.throws(() => { explicit.input = 0; }, TypeError);
});
