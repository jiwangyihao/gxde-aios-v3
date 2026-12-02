import { expect,test } from 'bun:test';
import { localPortalReport,saveLocalReport } from '../../../test/isolated-portal.js';

test.skipIf(process.platform!=='linux')('F130: originals with the same name produce stable, pixel-dependent colors in the Portal factory and CLI, without traffic',async()=>{
  const report=await localPortalReport(new URL('./image-color-host.mjs',import.meta.url));
  const cases=report.observation.cases,first=cases['majority-sea'],second=cases['majority-amber'];
  expect(first.name).toBe(second.name);expect(first.sha256).not.toBe(second.sha256);expect(first.runs).toEqual(Array(2).fill({kind:'text-result',values:['#256EA5']}));
  expect(second.cli.stdout).toBe('#E17A2F\n');expect(cases['opacity-weighted'].runs[0].values).toEqual(['#2464A4']);
  expect(cases['first-gif-frame'].runs[0].values).toEqual(['#256EA5']);expect(report.observation.rejected.transparent.cli.stdout).toBe('');
  expect(report.before.wireRequests).toEqual([]);expect(report.after).toEqual(report.before);
  await saveLocalReport(process.env.GXDE_COLOR_EVIDENCE_DIR,'colors.json',report);
},30000);
