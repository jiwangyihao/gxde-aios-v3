import {expect,test} from 'bun:test';
import {localPortalReport,saveLocalReport} from '../../../test/isolated-portal.js';

test.skipIf(process.platform!=='linux')('F037: the installed factory dispatches typed actions but only inspects or hands off saving an unclassified original',async()=>{
  const r=await localPortalReport(new URL('./factory-actions-host.mjs',import.meta.url));const {cases,denials,tamper,unknown}=r.observation;
  expect(cases.image.results.ocr.kind).toBe('composer');expect(cases.audio.results.play).toMatchObject({kind:'host-action',requiresUserConfirmation:true});
  expect(cases.opaque.results.inspect_file.headHex).toHaveLength(64);expect(unknown.opaque.sha256).toBe(cases.opaque.blob.sha256);
  expect(cases.empty.results.inspect_file.byteLength).toBe(0);expect(cases.legacyOpaque.results.preview).toBeUndefined();
  expect(denials.opaque.open.code).toBe('invalid');expect(r.observation.namedSubmission.code).toBe('invalid');
  expect(tamper.inspect.code).toBe('corrupt');expect(tamper.readForSave.code).toBe('corrupt');expect(r.after).toEqual(r.before);
  await saveLocalReport(process.env.GXDE_FACTORY_ACTIONS_EVIDENCE_DIR,'factory.json',r);
},30000);
