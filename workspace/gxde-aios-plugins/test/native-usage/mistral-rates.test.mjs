import assert from 'node:assert/strict';
import test from 'node:test';
import { lookupMistralRate } from '../../packages/workspace/src/rates/mistral.mjs';

/*
Evidence receipts: SHA-256 of complete decoded UTF-8 HTML response bodies.
ArchivedAt is the Wayback capture time, retrievedAt is this evidence retrieval.
The tests are offline; they do not re-fetch mutable vendor pages or call a model.

1. Old tariff, first observation: USD/M input 1.36, cached input 0.14, output 4.18.
   url: https://web.archive.org/web/20261021010020id_/https://docs.mistral.ai/models/mistral-large-4-0
   archivedAt: 2026-10-21T01:00:20.000Z
   retrievedAt: 2026-12-10T11:50:35.542Z
   sha256: 2005aad98fd12148a4ad85088ffe839a244754d30d14a5cfd425883ab3d5c288
   bytes: 1288669
2. Old tariff, last observation: same USD prices, not a new tariff revision.
   url: https://web.archive.org/web/20261029030243id_/https://docs.mistral.ai/models/mistral-large-4-0
   archivedAt: 2026-10-29T03:02:43.000Z
   retrievedAt: 2026-12-10T11:50:40.091Z
   sha256: 4379c834a1754d20c45d1f3d2ff52c0dcc89590b6dd211154b000265a6d3be0d
   bytes: 638422
3. Original release announcement: "Starting today" USD/M 0.70 / 0.07 / 2.10.
   url: https://web.archive.org/web/20261029141730id_/https://mistral.ai/news/mistral-large-4-oss/
   publishedAt: 2026-10-29T12:00:07.000Z
   archivedAt: 2026-10-29T14:17:30.000Z
   retrievedAt: 2026-12-10T11:52:07.241Z
   sha256: 7fd1beda21095922d0b994853f863c8fb3f0ea63810563ae8c99c03a113281b9
   bytes: 629179
4. Independent post-announcement model-card observation: USD/M 0.7 / 0.07 / 2.1.
   url: https://web.archive.org/web/20261031022840id_/https://docs.mistral.ai/models/mistral-large-4-0
   archivedAt: 2026-10-31T02:28:40.000Z
   retrievedAt: 2026-12-10T11:50:40.008Z
   sha256: 57ded6f86cd9f4236e2f7e1c8c4e66f67ec47206388413cac5cc37df1edaa458
   bytes: 639286
5. Archived model-card corroboration: USD/M 0.7 / 0.07 / 2.1.
   url: https://web.archive.org/web/20261208203710id_/https://docs.mistral.ai/models/mistral-large-4-0
   archivedAt: 2026-12-08T20:37:10.000Z
   retrievedAt: 2026-12-10T11:50:42.587Z
   sha256: 351328afa5bc39ecc7141f9ed39eb141c8da41057e06d39522ae0bec90efd0d4
   bytes: 347513
6. Direct current vendor review: unchanged USD/M 0.7 / 0.07 / 2.1.
   url: https://docs.mistral.ai/models/mistral-large-4-0
   asOf/retrievedAt: 2026-12-10T11:58:03.336Z
   sha256: aa2bdcb5c386d00eb4588dbde0e85aa63c07b896b2b26a2d7dfdb176de09b09d
   bytes: 347985

The October model cards explicitly name both mistral-large-4 and
mistral-large-4-0; the December card retains both in modelIds. The latest alias
is not promoted across the historical windows. No price is inferred from a
model-page slug, Large 3/2512, a different currency, or a 50% launch offer.

Previously retained third-wave corroboration (not a second price revision):
url: https://docs.mistral.ai/inference/pricing?currency=usd
capturedAt: 2026-12-03T06:05:07.088Z
readerTextSha256: be9ceb9449eca337bbc2795d03ac015d4b5a9dce0fe7941cc6e4fe5f0b903526
The dated USD quotation is 0.7 / 0.07 / 2.1; its capture date is not an expiry.

The latest published estimate is as of the December 10 review. Its exclusive
cutoff, 2026-12-11T00:00:00.000Z, is the local quote policy's complete UTC review
day, not a vendor expiry date. This review does not create another tariff or
expand the old observed window or the unproven October 29 transition gap.
*/

const origin = 'https://api.mistral.ai';
const model = 'mistral-large-4';
const oldFirst = Date.parse('2026-10-21T01:00:20.000Z');
const oldLast = Date.parse('2026-10-29T03:02:43.000Z');
const announced = Date.parse('2026-10-29T12:00:07.000Z');
const newLast = Date.parse('2026-12-10T23:59:59.999Z');
const reviewedAt = Date.parse('2026-12-10T11:58:03.336Z');
const lookup = at => lookupMistralRate({ origin, model, at });

for (const supportedModel of ['mistral-large-4', 'mistral-large-4-0']) {
  test(supportedModel + ' selects genuinely different USD tariffs by request time', () => {
    const earlier = lookupMistralRate({ origin, model: supportedModel, at: oldFirst });
    const later = lookupMistralRate({ origin, model: supportedModel, at: announced });
    assert.deepEqual(
      [earlier.currency, earlier.perTokens, earlier.input, earlier.cachedRead, earlier.output],
      ['USD', 1_000_000, 1.36, 0.14, 4.18],
    );
    assert.deepEqual(
      [later.currency, later.perTokens, later.input, later.cachedRead, later.output],
      ['USD', 1_000_000, 0.7, 0.07, 2.1],
    );
    assert.notEqual(earlier.revision, later.revision);
    assert.equal('cachedWrite' in earlier, false);
    assert.equal('cachedWrite' in later, false);
  });
}

test('coverage preserves the historical endpoints and the unknown transition gap', () => {
  assert.equal(lookup(oldFirst - 1), undefined);
  assert.equal(lookup(oldFirst).input, 1.36);
  assert.equal(lookup(Date.parse('2026-10-25T12:00:00.000Z')).input, 1.36);
  assert.equal(lookup(oldLast).input, 1.36);
  assert.equal(lookup(oldLast + 1), undefined);
  assert.equal(lookup(Date.parse('2026-10-29T06:00:00.000Z')), undefined);
  assert.equal(lookup(announced - 1), undefined);
  assert.equal(lookup(announced).input, 0.7);
  assert.equal(lookup(Date.parse('2026-12-03T06:05:07.088Z')).input, 0.7);
  assert.equal(lookup(newLast).input, 0.7);
  assert.equal(lookup(newLast + 1), undefined);
});

test('launch discounts, unobserved history and future dates remain unpriced', () => {
  for (const at of [
    Date.parse('2026-10-06T12:00:27.000Z'),
    Date.parse('2026-10-20T12:00:00.000Z'),
    Date.parse('2026-12-11T00:00:00.000Z'),
    Date.parse('2027-01-01T00:00:00.000Z'),
  ]) assert.equal(lookup(at), undefined);
});

test('dates distinguish observed coverage from the conservative announcement bound', () => {
  const earlier = lookup(oldFirst);
  const later = lookup(announced);
  assert.equal(earlier.origin, origin);
  assert.equal(earlier.tier, 'standard');
  assert.equal(earlier.effectiveFrom, oldFirst);
  assert.equal(earlier.effectiveTo, oldLast + 1);
  assert.equal(earlier.effectiveFromBasis, 'observed');
  assert.equal(earlier.source, 'https://web.archive.org/web/20261021010020/https://docs.mistral.ai/models/mistral-large-4-0');
  assert.equal(earlier.observedThroughSource, 'https://web.archive.org/web/20261029030243/https://docs.mistral.ai/models/mistral-large-4-0');
  assert.equal(earlier.effectiveToBasis, 'last-observed');
  assert.equal(earlier.effectiveTo, Date.parse(earlier.observedThrough) + 1);
  assert.equal(later.origin, origin);
  assert.equal(later.tier, 'standard');
  assert.equal(later.effectiveFrom, announced);
  assert.equal(later.effectiveTo, newLast + 1);
  assert.equal(later.effectiveFromBasis, 'announcement');
  assert.equal(later.source, 'https://docs.mistral.ai/models/mistral-large-4-0');
  assert.equal(later.announcementSource, 'https://web.archive.org/web/20261029141730/https://mistral.ai/news/mistral-large-4-oss/');
  assert.equal(later.observedThroughSource, later.source);
  assert.equal(later.observedThrough, '2026-12-10T11:58:03.336Z');
  assert.equal(later.asOf, '2026-12-10T11:58:03.336Z');
  assert.equal(later.reviewedAt, reviewedAt);
  assert.equal(later.sourceSha256, 'aa2bdcb5c386d00eb4588dbde0e85aa63c07b896b2b26a2d7dfdb176de09b09d');
});

test('the latest published estimate covers the UTC review day by local quote policy', () => {
  const rate = lookup(reviewedAt);
  assert.equal(rate.estimateBasis, 'latest-published-as-of-review');
  assert.equal(rate.effectiveToBasis, 'local-review-utc-day');
  assert.equal(lookup(Date.parse('2026-12-10T00:00:00.000Z')).input, 0.7);
  assert.equal(lookup(reviewedAt + 1).input, 0.7);
  assert.equal(lookup(newLast).input, 0.7);
  assert.equal(lookup(newLast + 1), undefined);
});

test('only the canonical official global HTTPS origin can select these prices', () => {
  for (const otherOrigin of [
    'http://api.mistral.ai',
    'https://api.eu.mistral.ai',
    'https://api.us.mistral.ai',
    'https://api.mistral.ai.example.invalid',
    'https://api.mistral.ai@proxy.example.invalid',
    'https://api.mistral.ai:8443',
    'http://127.0.0.1:8080',
    'https://openrouter.ai',
    'https://api.mistral.ai/v1',
    'https://api.mistral.ai/',
    'https://api.mistral.ai?region=eu',
    'mistral',
    undefined,
  ]) {
    for (const at of [oldFirst, announced]) {
      assert.equal(lookupMistralRate({ origin: otherOrigin, model, at }), undefined);
    }
  }
});

test('other model versions, mutable aliases and namespace lookalikes stay unknown', () => {
  for (const otherModel of [
    'mistral-large-latest',
    'mistral-large',
    'mistral-large-2512',
    'mistral-large-3',
    'mistral-large-4-preview',
    'mistralai/mistral-large-4',
    'Mistral-Large-4',
    'mistral-large-4 ',
    undefined,
  ]) {
    for (const at of [oldFirst, announced]) {
      assert.equal(lookupMistralRate({ origin, model: otherModel, at }), undefined);
    }
  }
});

test('timestamp inputs are finite epoch milliseconds without implicit parsing', () => {
  for (const at of [NaN, Infinity, -Infinity, undefined, null, String(oldFirst),
    '2026-10-21T01:00:20.000Z', new Date(oldFirst)]) {
    assert.equal(lookup(at), undefined);
  }
});

test('a caller cannot mutate a shared rate and corrupt subsequent estimates', () => {
  const rate = lookup(oldFirst);
  assert.throws(() => { rate.input = 0; }, TypeError);
  assert.throws(() => { rate.effectiveTo = Date.parse('2099-01-01T00:00:00.000Z'); }, TypeError);
  assert.equal(lookup(oldFirst).input, 1.36);
  assert.equal(lookup(newLast + 1), undefined);
});
