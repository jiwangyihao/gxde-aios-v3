import {expect,test} from 'bun:test';
import {localPortalReport,saveLocalReport} from '../../../test/isolated-portal.js';

test.skipIf(process.platform!=='linux')('F039: the local factory distinguishes link metadata, verified targets and undecodable originals without visiting them',async()=>{
  const report=await localPortalReport(new URL('./inspect-link-host.mjs',import.meta.url)),{cases,nonLinks}=report.observation;
  expect(cases['path-not-query'].result.link.fileType).toBe('image');expect(cases.page.result.link.fileType).toBe('page');
  expect(cases.magnet.result.link).toMatchObject({displayName:'档案 A+B',decodedUrl:null});
  expect(cases.thunder.decodedCopy.text).toBe(cases.thunder.result.link.decodedUrl);expect(cases.thunder.copied.text).not.toBe(cases.thunder.decodedCopy.text);
  expect(cases['thunder-url-safe'].result.link.fileType).toBe('audio');expect(cases.junk.result.link.decodedUrl).toBeNull();
  expect(cases.junk.copied.text).toBe(cases.junk.result.link.raw);expect(cases.utf8.refusal).toBe('invalid');
  expect(nonLinks.map((n:{copied:{text:string}})=>n.copied.text)).toContain('https:///missing-authority');
  expect(report.observation.observedAsyncChildStarts).toBe(0);expect(report.after).toEqual(report.before);
  await saveLocalReport(process.env.GXDE_LINK_INFO_EVIDENCE_DIR,'link-info.json',report);
},30000);
