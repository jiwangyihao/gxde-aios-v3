import {expect,test} from 'bun:test';
import {localPortalReport,saveLocalReport} from '../../../test/isolated-portal.js';

test.skipIf(process.platform!=='linux')('F042: real Chinese words and original UTF-16 boundaries agree with an independent ICU break iterator',async()=>{
  const report=await localPortalReport(new URL('./segment-words-host.mjs',import.meta.url));const {cases,invalidFile}=report.observation;
  expect(cases.chinese.result.words).toEqual(cases.chinese.independentWords);
  expect(cases.mixed.result.words.map((w:{text:string})=>w.text)).toContain('Cafe\u0301');
  expect(cases.file.result.words).toEqual(cases.file.independentWords);expect(cases.empty.result.words).toEqual([]);expect(cases.emptyFile.result.words).toEqual([]);
  expect(cases.beyondOldLimit.result.words).toEqual([{text:'北京',start:20001,end:20003}]);expect(invalidFile.code).toBe('invalid');
  expect(report.after).toEqual(report.before);await saveLocalReport(process.env.GXDE_WORDS_EVIDENCE_DIR,'segments.json',report);
},30000);
