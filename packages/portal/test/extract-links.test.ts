import {expect,test} from 'bun:test';
import {localPortalReport,saveLocalReport} from '../../../test/isolated-portal.js';

test.skipIf(process.platform!=='linux')('F043: original text and a selected UTF-8 file return source-ordered link spans without visiting candidates',async()=>{
  const report=await localPortalReport(new URL('./extract-links-host.mjs',import.meta.url));
  const {cases,during,observedEndpoint}=report.observation;
  expect(cases.text.result.values[0]).toBe(observedEndpoint);
  expect(cases.text.result.values).toContain('team%notes+blue@paper.invalid');
  expect(cases.file.result.values).not.toContain(cases.file.name);expect(cases.noMatchFile.result.values).toEqual([]);
  expect(cases.atLimit.bytes).toBe(512*1024);expect(report.observation.invalid.code).toBe('invalid');
  expect(during).toEqual({connections:0,requests:[]});expect(report.after).toEqual(report.before);
  expect(report.receiverControlAfter).toEqual({connections:1,requests:[{method:'HEAD',path:'/receiver-control-only'}],status:204});
  await saveLocalReport(process.env.GXDE_LINKS_EVIDENCE_DIR,'links.json',report);
},30000);
