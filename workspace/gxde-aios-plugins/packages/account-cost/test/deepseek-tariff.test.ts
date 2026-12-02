import { expect, test } from 'bun:test';
import { deepseekCatalogRate } from '../src/deepseek-tariff.js';

const FLASH_ALIASES = ['deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-flash-vision-exp'] as const;
const MODELS = [...FLASH_ALIASES, 'deepseek-v4-pro'];
const AUGUST_TABLE = 'https://api-docs.deepseek.com/zh-cn/news/news260813/';
const FLASH_TABLE = 'https://api-docs.deepseek.com/zh-cn/news/news260910/';
const INITIAL_FROM = Date.parse('2026-08-16T16:00:00Z');
const VISION_FROM = Date.parse('2026-08-21T16:00:00Z');
const WEEKENDS_FROM = Date.parse('2026-08-22T16:00:00Z');
const FLASH_FROM = Date.parse('2026-09-10T04:00:00Z');
const PRO_HOLIDAYS_FROM = Date.parse('2026-09-19T16:00:00Z');
const EVIDENCE_UNTIL = Date.parse('2026-12-02T16:00:00Z');

function quote(model: string, instant: string) {
  return deepseekCatalogRate(model, Date.parse(instant));
}

const DAILY_EDGES = [
  ['00:59:59.999Z', 'off-peak'],
  ['01:00:00.000Z', 'peak'],
  ['03:59:59.999Z', 'peak'],
  ['04:00:00.000Z', 'off-peak'],
  ['05:59:59.999Z', 'off-peak'],
  ['06:00:00.000Z', 'peak'],
  ['09:59:59.999Z', 'peak'],
  ['10:00:00.000Z', 'off-peak'],
] as const;

test('every current Flash alias returns both CNY bands with the dated source window', () => {
  for (const model of FLASH_ALIASES) {
    const metadata = {
      currency: 'CNY', source: FLASH_TABLE, timeZone: 'Asia/Shanghai',
      version: 'deepseek-flash-cny-2026-09-10', fromInclusive: FLASH_FROM, untilExclusive: EVIDENCE_UNTIL,
    } as const;
    expect(quote(model, '2026-12-02T01:00:00Z')).toEqual({ ...metadata, band: 'peak', input: 2, output: 8, cachedRead: 0.04 });
    expect(quote(model, '2026-12-02T04:00:00Z')).toEqual({ ...metadata, band: 'off-peak', input: 1, output: 4, cachedRead: 0.02 });
  }
});

test('current Pro retains its own prices rather than the cancelled Flash reroute', () => {
  const metadata = {
    currency: 'CNY', source: AUGUST_TABLE, timeZone: 'Asia/Shanghai',
    scheduleSource: 'https://img.ithome.com/newsuploadfiles/2026/9/598f3255-c82e-4a56-b0ab-476ba7082dad.png',
    version: 'deepseek-v4-pro-cny-holidays-2026-09-20', fromInclusive: PRO_HOLIDAYS_FROM, untilExclusive: EVIDENCE_UNTIL,
  } as const;
  expect(quote('deepseek-v4-pro', '2026-12-02T01:00:00Z')).toEqual({ ...metadata, band: 'peak', input: 9, output: 27, cachedRead: 0.3 });
  expect(quote('deepseek-v4-pro', '2026-12-02T04:00:00Z')).toEqual({ ...metadata, band: 'off-peak', input: 4.5, output: 13.5, cachedRead: 0.15 });
});

test('the first supported revision starts at the announced August effectivity, not model launch', () => {
  for (const [model, input, output, cachedRead] of [
    ['deepseek-v4-flash', 3, 9, 0.1],
    ['deepseek-v4-pro', 9, 27, 0.3],
  ] as const) {
    expect(deepseekCatalogRate(model, INITIAL_FROM - 1)).toBeUndefined();
    expect(deepseekCatalogRate(model, INITIAL_FROM)).toEqual({
      currency: 'CNY', source: AUGUST_TABLE, timeZone: 'Asia/Shanghai',
      version: model + '-cny-2026-08-17', fromInclusive: INITIAL_FROM, untilExclusive: WEEKENDS_FROM,
      band: 'off-peak', input: input / 2, output: output / 2, cachedRead: cachedRead / 2,
    });
    expect(quote(model, '2026-08-17T01:00:00Z')).toMatchObject({ band: 'peak', input, output, cachedRead });
  }
});

test('Vision starts with the first complete corroborated day, not an invented intra-day launch', () => {
  expect(deepseekCatalogRate('deepseek-v4-flash-vision-exp', INITIAL_FROM)).toBeUndefined();
  expect(quote('deepseek-v4-flash-vision-exp', '2026-08-21T01:00:00Z')).toBeUndefined();
  expect(deepseekCatalogRate('deepseek-v4-flash-vision-exp', VISION_FROM - 1)).toBeUndefined();
  expect(deepseekCatalogRate('deepseek-v4-flash-vision-exp', VISION_FROM)).toEqual({
    currency: 'CNY', source: AUGUST_TABLE, timeZone: 'Asia/Shanghai',
    version: 'deepseek-v4-flash-vision-exp-cny-2026-08-22', fromInclusive: VISION_FROM, untilExclusive: WEEKENDS_FROM,
    band: 'off-peak', input: 1.5, output: 4.5, cachedRead: 0.05,
  });
});

test('September effectivity changes the rates and admits the newly documented short alias', () => {
  for (const model of ['deepseek-v4-flash', 'deepseek-v4-flash-vision-exp']) {
    expect(deepseekCatalogRate(model, FLASH_FROM - 1)).toMatchObject({
      input: 3, output: 9, cachedRead: 0.1, band: 'peak', untilExclusive: FLASH_FROM,
    });
  }
  expect(deepseekCatalogRate('deepseek-flash', INITIAL_FROM)).toBeUndefined();
  expect(deepseekCatalogRate('deepseek-flash', FLASH_FROM - 1)).toBeUndefined();
  for (const model of FLASH_ALIASES) {
    expect(deepseekCatalogRate(model, FLASH_FROM)).toMatchObject({
      input: 1, output: 4, cachedRead: 0.02, band: 'off-peak', fromInclusive: FLASH_FROM,
      version: 'deepseek-flash-cny-2026-09-10',
    });
  }
});

test('Pro retains August prices after the cancelled September migration; source snapshots explain holiday treatment', () => {
  for (const instant of ['2026-09-10T03:59:59.999Z', '2026-09-14T03:59:59.999Z', '2026-09-14T06:00:00Z']) {
    expect(quote('deepseek-v4-pro', instant)).toMatchObject({ band: 'peak', input: 9, output: 27, cachedRead: 0.3, source: AUGUST_TABLE });
  }
  expect(quote('deepseek-v4-pro', '2026-09-14T04:00:00Z')).toMatchObject({ band: 'off-peak', input: 4.5 });
  expect(deepseekCatalogRate('deepseek-v4-pro', PRO_HOLIDAYS_FROM - 1)?.untilExclusive).toBe(PRO_HOLIDAYS_FROM);
  for (const t of [PRO_HOLIDAYS_FROM, Date.parse('2026-10-01T01:00:00Z')]) {
    expect(deepseekCatalogRate('deepseek-v4-pro', t)).toMatchObject({ fromInclusive: PRO_HOLIDAYS_FROM, band: 'off-peak', input: 4.5 });
  }
});

test('all four Beijing daily edges are half-open for every current model', () => {
  for (const model of MODELS) {
    for (const [time, band] of DAILY_EDGES) {
      const multiplier = band === 'peak' ? 1 : 0.5;
      const pro = model === 'deepseek-v4-pro';
      expect(quote(model, '2026-12-02T' + time)).toMatchObject({
        band, input: (pro ? 9 : 2) * multiplier, output: (pro ? 27 : 8) * multiplier,
        cachedRead: (pro ? 0.3 : 0.04) * multiplier,
      });
    }
  }
});

test('August weekend revision is not retroactive: Saturday still alternates, Sunday is entirely off-peak', () => {
  for (const model of ['deepseek-v4-flash', 'deepseek-v4-flash-vision-exp', 'deepseek-v4-pro']) {
    expect(deepseekCatalogRate(model, WEEKENDS_FROM - 1)?.untilExclusive).toBe(WEEKENDS_FROM);
    expect(deepseekCatalogRate(model, WEEKENDS_FROM)).toMatchObject({ fromInclusive: WEEKENDS_FROM, band: 'off-peak' });
    for (const [time, band] of DAILY_EDGES) {
      const full = model === 'deepseek-v4-pro' ? 9 : 3;
      expect(quote(model, '2026-08-22T' + time)).toMatchObject({ band, input: full * (band === 'peak' ? 1 : 0.5) });
      expect(quote(model, '2026-08-23T' + time)).toMatchObject({ band: 'off-peak', input: full / 2 });
    }
    expect(quote(model, '2026-08-24T01:00:00Z')?.band).toBe('peak');
  }
});

test('September weekends and Beijing midnight never use the host timezone or UTC weekday', () => {
  for (const model of FLASH_ALIASES) {
    for (const instant of [
      '2026-09-11T15:59:59.999Z', '2026-09-11T16:00:00Z',
      '2026-09-12T01:00:00Z', '2026-09-12T06:00:00Z',
      '2026-09-13T01:00:00Z', '2026-09-13T06:00:00Z',
      '2026-09-13T15:59:59.999Z', '2026-09-13T16:00:00Z',
      '2026-09-14T00:59:59.999Z',
    ]) {
      expect(quote(model, instant)).toMatchObject({ band: 'off-peak', input: 1, output: 4, cachedRead: 0.02 });
    }
    expect(quote(model, '2026-09-11T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
    expect(quote(model, '2026-09-14T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
  }
});

test('the verified 2026 Mid-Autumn holiday starts and ends on Beijing civil-day boundaries', () => {
  for (const model of FLASH_ALIASES) {
    expect(quote(model, '2026-09-24T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
    for (const instant of [
      '2026-09-24T15:59:59.999Z', '2026-09-24T16:00:00Z',
      '2026-09-25T01:00:00Z', '2026-09-25T06:00:00Z',
      '2026-09-26T01:00:00Z', '2026-09-27T01:00:00Z',
      '2026-09-27T15:59:59.999Z', '2026-09-27T16:00:00Z',
    ]) {
      expect(quote(model, instant)).toMatchObject({ band: 'off-peak', input: 1 });
    }
    expect(quote(model, '2026-09-28T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
  }
});

test('Golden Week covers all seven verified 2026 dates, not just October 1 or weekends', () => {
  for (const model of FLASH_ALIASES) {
    expect(quote(model, '2026-09-30T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
    for (const instant of [
      '2026-09-30T15:59:59.999Z', '2026-09-30T16:00:00Z',
      '2026-10-07T15:59:59.999Z', '2026-10-07T16:00:00Z',
    ]) {
      expect(quote(model, instant)).toMatchObject({ band: 'off-peak', input: 1 });
    }
    for (const day of ['01', '02', '03', '04', '05', '06', '07']) {
      for (const hour of ['01', '06']) {
        expect(quote(model, '2026-10-' + day + 'T' + hour + ':00:00Z')).toMatchObject({
          band: 'off-peak', input: 1, output: 4, cachedRead: 0.02,
        });
      }
    }
    expect(quote(model, '2026-10-08T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
  }
});

test('government-adjusted working weekends remain off-peak under the provider weekend exclusion', () => {
  for (const model of FLASH_ALIASES) {
    for (const day of ['2026-09-20', '2026-10-10']) {
      for (const hour of ['01', '06']) {
        expect(quote(model, day + 'T' + hour + ':00:00Z')).toMatchObject({ band: 'off-peak', input: 1 });
      }
    }
    expect(quote(model, '2026-10-09T01:00:00Z')).toMatchObject({ band: 'peak', input: 2 });
  }
});

test('the October model upgrade does not invent a tariff revision or retire compatibility aliases', () => {
  for (const model of FLASH_ALIASES) {
    for (const instant of ['2026-10-16T01:00:00Z', '2026-10-19T01:00:00Z']) {
      expect(quote(model, instant)).toMatchObject({
        version: 'deepseek-flash-cny-2026-09-10', fromInclusive: FLASH_FROM,
        band: 'peak', input: 2, output: 8, cachedRead: 0.04,
      });
    }
  }
});

test('evidence expires at the end of the last corroborated Beijing day, including future holiday requests', () => {
  for (const model of MODELS) {
    expect(deepseekCatalogRate(model, EVIDENCE_UNTIL - 1)).toMatchObject({ band: 'off-peak', untilExclusive: EVIDENCE_UNTIL });
    expect(deepseekCatalogRate(model, EVIDENCE_UNTIL)).toBeUndefined();
    expect(quote(model, '2026-12-03T01:00:00Z')).toBeUndefined();
    expect(quote(model, '2027-10-01T01:00:00Z')).toBeUndefined();
    expect(quote(model, '2026-01-01T01:00:00Z')).toBeUndefined();
  }
});

test('unrecognized, retired, display, and near-matching model names have no inferred tariff', () => {
  for (const model of [
    '', 'deepseek-chat', 'deepseek-reasoner', 'deepseek-pro', 'deepseek-v4.1-flash',
    'DeepSeek-V4.1-Flash-1017', 'DeepSeek-V4-Pro-0813', 'deepseek-flash ',
    'DEEPSEEK-FLASH', 'gateway/deepseek-flash', 'constructor', '__proto__',
  ]) {
    expect(quote(model, '2026-08-24T01:00:00Z')).toBeUndefined();
    expect(quote(model, '2026-12-02T01:00:00Z')).toBeUndefined();
  }
});
