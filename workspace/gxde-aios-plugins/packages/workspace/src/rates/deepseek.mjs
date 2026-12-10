const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const BEIJING_OFFSET = 8 * HOUR;

// The dated announcement and its CNY table explicitly start at noon Beijing:
// https://api-docs.deepseek.com/news/news260910/
// https://api-docs.deepseek.com/zh-cn/img/v4.1_260910_price_cn.jpeg
// The English table explicitly excludes weekends AND public holidays:
// https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg
const EFFECTIVE_FROM = Date.parse('2026-09-10T04:00:00Z');

// Both current official pages were independently read at this instant:
// https://api-docs.deepseek.com/quick_start/pricing/
// https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
// They preserve Flash prices and explicitly quote Pro with the same schedule.
// This is an evidence review time, NOT Pro's unknown supplier effective date.
// The 2026-10-17 changelog also explicitly preserves the Flash API price:
// https://api-docs.deepseek.com/updates/#date-2026-10-17
const REVIEWED_AT = Date.parse('2026-12-10T11:58:27.278Z');
const EVIDENCE_UNTIL = REVIEWED_AT + 1; // Include the observed millisecond.

// Only the separate what-if projection may extend the observed policy beyond
// the evidence cutoff. The verified holiday calendar limits that projection;
// it is neither evidence of continued tariff validity nor a supplier expiry.
const CALENDAR_UNTIL = Date.parse('2026-12-31T16:00:00Z');

// All Chinese public holidays within this interval, in Beijing civil time.
// State Council 2026 schedule, 国办发明电〔2025〕7号:
// https://www.gov.cn/zhengce/content/202511/content_7047090.htm
// Mid-Autumn: Sep 25–27; National Day: Oct 1–7, inclusive.
// Sep 20 and Oct 10 are working weekends in that calendar, but remain
// off-peak: DeepSeek's table explicitly excludes weekends in full.
const MID_AUTUMN_FROM = Date.parse('2026-09-24T16:00:00Z');
const MID_AUTUMN_TO = Date.parse('2026-09-27T16:00:00Z');
const NATIONAL_DAY_FROM = Date.parse('2026-09-30T16:00:00Z');
const NATIONAL_DAY_TO = Date.parse('2026-10-07T16:00:00Z');

const common = {
  currency: 'CNY',
  perTokens: 1_000_000,
  calendarSource: 'https://www.gov.cn/zhengce/content/202511/content_7047090.htm',
  timeZone: 'Asia/Shanghai',
  reviewedAt: REVIEWED_AT,
  evidenceUntil: EVIDENCE_UNTIL,
  reviewPriceSource: 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
  reviewScheduleSource: 'https://api-docs.deepseek.com/quick_start/pricing/',
};

// The tables separately quote cache-hit and cache-miss input, but no cache-write
// product. Both explicitly make off-peak prices half of the peak prices.
function bands(policy, input, output, cachedRead) {
  const metadata = { ...common, ...policy };
  return {
    peak: Object.freeze({ ...metadata, input, output, cachedRead, period: 'peak' }),
    offPeak: Object.freeze({
      ...metadata, input: input / 2, output: output / 2, cachedRead: cachedRead / 2, period: 'off-peak',
    }),
  };
}

const HISTORICAL_FLASH = bands({
  source: 'https://api-docs.deepseek.com/news/news260910/',
  priceSource: 'https://api-docs.deepseek.com/zh-cn/img/v4.1_260910_price_cn.jpeg',
  scheduleSource: 'https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg',
  revision: 'deepseek-flash-cny-2026-09-10',
  effectiveFrom: EFFECTIVE_FROM,
  effectiveTo: EVIDENCE_UNTIL,
  effectiveFromBasis: 'announcement',
  effectiveToBasis: 'last-observed',
  supplierEffectiveFrom: EFFECTIVE_FROM,
  supplierEffectiveFromSource: 'https://api-docs.deepseek.com/news/news260910/',
  applicability: 'historical',
}, 2, 8, 0.04);

const observedPolicy = {
  source: 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
  priceSource: 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
  scheduleSource: 'https://api-docs.deepseek.com/quick_start/pricing/',
  effectiveFrom: REVIEWED_AT,
  effectiveTo: EVIDENCE_UNTIL,
  effectiveFromBasis: 'observed',
  effectiveToBasis: 'last-observed',
  applicability: 'as-of',
};

// Pro's current unit prices and weekday/holiday policy are directly published,
// but their combined historical effective instant is not supplied by this page.
// Do not backdate this quote to midnight, the model release, or the Flash change.
const OBSERVED_PRO = bands({
  ...observedPolicy,
  revision: 'deepseek-v4-pro-cny-asof-2026-12-10',
}, 9, 27, 0.30);

const projectionPolicy = {
  ...observedPolicy,
  effectiveFrom: EVIDENCE_UNTIL,
  effectiveTo: CALENDAR_UNTIL,
  effectiveFromBasis: 'projection',
  effectiveToBasis: 'calendar-coverage',
};

const PROJECTED_FLASH = bands({
  ...projectionPolicy,
  revision: 'deepseek-flash-cny-asof-2026-12-10',
  supplierEffectiveFrom: EFFECTIVE_FROM,
  supplierEffectiveFromSource: 'https://api-docs.deepseek.com/news/news260910/',
}, 2, 8, 0.04);

const PROJECTED_PRO = bands({
  ...projectionPolicy,
  revision: 'deepseek-v4-pro-cny-asof-2026-12-10',
}, 9, 27, 0.30);

/**
 * Pure evidence-bounded lookup, never an upstream bill or a future projection.
 * at is explicit epoch milliseconds. effectiveFrom/effectiveTo are half-open
 * coverage bounds qualified by their Basis fields, not necessarily supplier
 * effective dates. reviewedAt/evidenceUntil record the actual source review.
 * No quote is returned at or after evidenceUntil. Pro is never backdated.
 * origin must be the exact canonical official origin, not a base URL; the
 * caller must establish a supported actual route. No I/O or implicit time.
 * @param {{origin: string, model: string, at: number}} request
 */
export function lookupDeepSeekRate({ origin, model, at }) {
  if (origin !== 'https://api.deepseek.com' || !Number.isSafeInteger(at)
      || at < EFFECTIVE_FROM || at >= EVIDENCE_UNTIL) return undefined;

  let rates;
  switch (model) {
    case 'deepseek-flash':
    case 'deepseek-v4-flash':
    case 'deepseek-v4-flash-vision-exp':
      rates = HISTORICAL_FLASH;
      break;
    case 'deepseek-v4-pro':
      if (at < REVIEWED_AT) return undefined;
      rates = OBSERVED_PRO;
      break;
    default:
      return undefined;
  }
  return periodRate(rates, at);
}

/**
 * Explicit what-if projection using the last reviewed policy, NOT evidence
 * that the tariff remained valid at at. Never called by lookupDeepSeekRate.
 * Only future instants outside the evidence window and inside the verified
 * calendar are eligible. Callers must retain the as-of/projection metadata.
 * @param {{origin: string, model: string, at: number}} request
 */
export function projectDeepSeekRate({ origin, model, at }) {
  if (origin !== 'https://api.deepseek.com' || !Number.isSafeInteger(at)
      || at < EVIDENCE_UNTIL || at >= CALENDAR_UNTIL) return undefined;

  let rates;
  switch (model) {
    case 'deepseek-flash':
    case 'deepseek-v4-flash':
    case 'deepseek-v4-flash-vision-exp':
      rates = PROJECTED_FLASH;
      break;
    case 'deepseek-v4-pro':
      rates = PROJECTED_PRO;
      break;
    default:
      return undefined;
  }
  return periodRate(rates, at);
}

function periodRate(rates, at) {
  // Fixed UTC+08 arithmetic is independent of host locale, timezone and DST.
  const beijingTime = at + BEIJING_OFFSET;
  const timeOfDay = beijingTime % DAY;
  if (!((timeOfDay >= 9 * HOUR && timeOfDay < 12 * HOUR)
      || (timeOfDay >= 14 * HOUR && timeOfDay < 18 * HOUR))) return rates.offPeak;

  // Unix day zero was Thursday. Weekends and holidays have no peak hours.
  const weekday = (Math.floor(beijingTime / DAY) + 4) % 7;
  if (weekday === 0 || weekday === 6
      || (at >= MID_AUTUMN_FROM && at < MID_AUTUMN_TO)
      || (at >= NATIONAL_DAY_FROM && at < NATIONAL_DAY_TO)) return rates.offPeak;
  return rates.peak;
}
