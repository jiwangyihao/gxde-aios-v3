import type { CatalogRate } from './types.js';

const AUGUST_TABLE = 'https://api-docs.deepseek.com/zh-cn/news/news260813/';
const FLASH_TABLE = 'https://api-docs.deepseek.com/zh-cn/news/news260910/';
// Public copies of the supplier's 8/23 notice and its September billing-console clarification.
const WEEKEND_NOTICE = 'https://img.ithome.com/newsuploadfiles/2026/8/84ef6f59-f806-404d-b171-c5ec67bb8133.jpg';
const HOLIDAY_NOTICE = 'https://img.ithome.com/newsuploadfiles/2026/9/598f3255-c82e-4a56-b0ab-476ba7082dad.png';
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const BEIJING_OFFSET = 8 * HOUR;

// Official announcement and its CNY table (prices per million tokens):
// https://api-docs.deepseek.com/news/news260813/
// https://api-docs.deepseek.com/zh-cn/img/v4_260813_price_cn.png
// Effective 2026-08-17 00:00 Beijing; the original peak hours apply EVERY day.
// This is our earliest supported tariff, not the models' launch date.
const INITIAL_FROM = Date.parse('2026-08-16T16:00:00Z');

// The 2026-08-21 release quotes V4-Flash pricing for Vision-Exp but no release
// time. Start at the next complete Beijing day, not an invented launch instant:
// https://api-docs.deepseek.com/zh-cn/news/news260821/
const VISION_FROM = Date.parse('2026-08-21T16:00:00Z');
// DeepSeek's letter continues weekday prices but exempts weekends from 8/23 00:00 Beijing, NOT retroactively.
const WEEKENDS_FROM = Date.parse('2026-08-22T16:00:00Z');

// This revision documents all three Flash aliases and the new rate/calendar:
// https://api-docs.deepseek.com/news/news260910/
// https://api-docs.deepseek.com/zh-cn/img/v4.1_260910_price_cn.jpeg
// https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg
// The English table explicitly makes weekends AND public holidays off-peak.
const FLASH_FROM = Date.parse('2026-09-10T04:00:00Z');

// The 10-17 update changes the served Flash model, not its tariff or API name:
// https://api-docs.deepseek.com/news/news261017/
// https://api-docs.deepseek.com/zh-cn/updates/ (2026-10-17 entry).
// That changelog's 09-10 entry also cancels the proposed 09-14 Pro -> Flash
// reroute and retains Pro billing. Do not implement the superseded proposal.
// Dated notice published Sep 19: adjusted working weekends and public holidays are off-peak, including for Pro.
// Sep 20 is the first complete documented civil day, not an invented intra-day price change. No intervening
// statutory holiday is unaccounted for. The next starts Sep 25; Pro retains its August unit prices.
const PRO_HOLIDAYS_FROM = Date.parse('2026-09-19T16:00:00Z');
// End of the last corroborated Beijing civil day, NOT an official expiry.
const EVIDENCE_UNTIL = Date.parse('2026-12-02T16:00:00Z');

// State Council 2026 schedule, 国办发明电〔2025〕7号, published 2025-11-04:
// https://www.gov.cn/zhengce/content/202511/content_7047090.htm
// These are all holiday intervals inside the supported weekday-calendar window.
// Mid-Autumn: Sep 25-27. National Day: Oct 1-7, inclusive (Beijing dates).
// Sep 20 and Oct 10 are adjusted working weekends, but DeepSeek explicitly
// excludes weekends, not merely non-working days. They remain off-peak.
const MID_AUTUMN_FROM = Date.parse('2026-09-24T16:00:00Z');
const MID_AUTUMN_UNTIL = Date.parse('2026-09-27T16:00:00Z');
const NATIONAL_DAY_FROM = Date.parse('2026-09-30T16:00:00Z');
const NATIONAL_DAY_UNTIL = Date.parse('2026-10-07T16:00:00Z');

type RateBands = { peak: CatalogRate; offPeak: CatalogRate };

function bands(version: string, source: string, fromInclusive: number, untilExclusive: number, input: number, output: number, cachedRead: number, scheduleSource?: string): RateBands {
  const common = { currency: 'CNY', source, version, fromInclusive, untilExclusive, timeZone: 'Asia/Shanghai' as const, ...(scheduleSource && { scheduleSource }) };
  // Reuse immutable quotes; cache writes are not separately quoted by these tables.
  return {
    peak: Object.freeze<CatalogRate>({ ...common, input, output, cachedRead, band: 'peak' }),
    offPeak: Object.freeze<CatalogRate>({ ...common, input: input / 2, output: output / 2, cachedRead: cachedRead / 2, band: 'off-peak' }),
  };
}

const ORIGINAL_FLASH = bands('deepseek-v4-flash-cny-2026-08-17', AUGUST_TABLE, INITIAL_FROM, WEEKENDS_FROM, 3, 9, 0.1);
const ORIGINAL_VISION = bands('deepseek-v4-flash-vision-exp-cny-2026-08-22', AUGUST_TABLE, VISION_FROM, WEEKENDS_FROM, 3, 9, 0.1);
const ORIGINAL_PRO = bands('deepseek-v4-pro-cny-2026-08-17', AUGUST_TABLE, INITIAL_FROM, WEEKENDS_FROM, 9, 27, 0.3);
const WEEKEND_FLASH = bands('deepseek-v4-flash-cny-weekends-2026-08-23', AUGUST_TABLE, WEEKENDS_FROM, FLASH_FROM, 3, 9, 0.1, WEEKEND_NOTICE);
const WEEKEND_PRO = bands('deepseek-v4-pro-cny-weekends-2026-08-23', AUGUST_TABLE, WEEKENDS_FROM, PRO_HOLIDAYS_FROM, 9, 27, 0.3, WEEKEND_NOTICE);
const CURRENT_FLASH = bands('deepseek-flash-cny-2026-09-10', FLASH_TABLE, FLASH_FROM, EVIDENCE_UNTIL, 2, 8, 0.04);
const CURRENT_PRO = bands('deepseek-v4-pro-cny-holidays-2026-09-20', AUGUST_TABLE, PRO_HOLIDAYS_FROM, EVIDENCE_UNTIL, 9, 27, 0.3, HOLIDAY_NOTICE);

function isPeak(requestedAt: number, weekdayCalendar: boolean): boolean {
  const beijingTime = requestedAt + BEIJING_OFFSET;
  const timeOfDay = beijingTime % DAY;
  if (!((timeOfDay >= 9 * HOUR && timeOfDay < 12 * HOUR) || (timeOfDay >= 14 * HOUR && timeOfDay < 18 * HOUR))) return false;
  if (!weekdayCalendar) return true;

  // Unix day zero was Thursday. Fixed UTC+08 arithmetic never uses host locale,
  // system timezone, DST settings, or an unbounded recurring holiday calendar.
  const weekday = (Math.floor(beijingTime / DAY) + 4) % 7;
  return weekday !== 0 && weekday !== 6
    && !(requestedAt >= MID_AUTUMN_FROM && requestedAt < MID_AUTUMN_UNTIL)
    && !(requestedAt >= NATIONAL_DAY_FROM && requestedAt < NATIONAL_DAY_UNTIL);
}

/** Offline CNY quote; caller validates the instant, official route, and override. */
export function deepseekCatalogRate(model: string, requestedAt: number): CatalogRate | undefined {
  if (requestedAt < INITIAL_FROM || requestedAt >= EVIDENCE_UNTIL) return undefined;

  let rates: RateBands;
  switch (model) {
    case 'deepseek-flash':
      if (requestedAt < FLASH_FROM) return undefined;
      rates = CURRENT_FLASH;
      break;
    case 'deepseek-v4-flash':
      rates = requestedAt < WEEKENDS_FROM ? ORIGINAL_FLASH : requestedAt < FLASH_FROM ? WEEKEND_FLASH : CURRENT_FLASH;
      break;
    case 'deepseek-v4-flash-vision-exp':
      if (requestedAt < VISION_FROM) return undefined;
      rates = requestedAt < WEEKENDS_FROM ? ORIGINAL_VISION : requestedAt < FLASH_FROM ? WEEKEND_FLASH : CURRENT_FLASH;
      break;
    case 'deepseek-v4-pro':
      rates = requestedAt < WEEKENDS_FROM ? ORIGINAL_PRO : requestedAt < PRO_HOLIDAYS_FROM ? WEEKEND_PRO : CURRENT_PRO;
      break;
    default:
      return undefined;
  }
  return isPeak(requestedAt, requestedAt >= WEEKENDS_FROM) ? rates.peak : rates.offPeak;
}
