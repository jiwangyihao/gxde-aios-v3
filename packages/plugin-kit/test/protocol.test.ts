import { describe, expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ContributionsPlugin } from '@dsh-go/plugin-kit';
import { contract, contractsDir, shared } from '../../../test/contracts.js';
import type { SlotItem } from '../src/index.js';
import { projectSlots, validateView, validateWire } from '../src/index.js';
type Response = { plugins: ContributionsPlugin[] };
const wire = shared<Response>(contract.parts.uiFixture);
const row = wire.plugins[0];
const cases = shared<{cases:{id:string; fixture?:string; input?:Response; expected:SlotItem[]}[]}>('ui/projection-cases.json');
const sorted = (items:SlotItem[]) => items.map(i=>[i.slot,i.surface,i.pkg,i.id].join('\0')).sort();
describe('DSH native wire, Qt-only placement', () => {
  test('distributed layout is the shared Qt projection, unchanged', () => {
    expect(readFileSync(new URL('../dist/slots.json',import.meta.url))).toEqual(readFileSync(resolve(contractsDir,contract.parts.qtProjection)));
  });
  test('shared schema files are byte-identical to the pinned SDK', () => {
    for (const name of ['manifest','contributions','view','invoke','stream']) {
      const file=name+'.schema.json';
      expect(readFileSync(resolve(contractsDir,contract.parts.uiSchema,file))).toEqual(readFileSync(new URL(import.meta.resolve('@dsh-go/plugin-kit/schema/'+file))));
    }
  });
  for (const c of cases.cases) test('shared projection: '+c.id, () => {
    const response = c.fixture ? shared<Response>('ui/'+c.fixture) : c.input!;
    expect(sorted(response.plugins.flatMap(projectSlots))).toEqual(sorted(c.expected));
  });
  test('shared negative invoke and manifest samples are rejected', () => {
    const negative=shared<{cases:{id:string;schema:string;value:unknown}[]}>('ui/negative-cases.json');
    for (const c of negative.cases) {
      const name=c.schema.split('.')[0];
      if (name!=='manifest' && name!=='invoke') throw new Error('Unhandled shared negative case: '+c.id);
      expect(validateWire(name,c.value).length).toBeGreaterThan(0);
    }
  });
  test('all seven upstream surfaces land in six distinct native slots', () => {
    expect(validateWire('contributions', wire)).toEqual([]);
    const items = projectSlots(row);
    expect(new Set(items.map(x => x.slot))).toEqual(new Set(['topbar','sidebar','composer','message-footer','settings','floating-panel']));
    expect(items.filter(x => x.id === 'workspace' && x.slot === 'settings')).toHaveLength(1);
    expect(new Set(items.map(x => x.surface)).size).toBe(7);
    expect(projectSlots({...row, state:'degraded', native:false})).toEqual([]);
    expect(projectSlots({...row, contributes:{...row.contributes, panels:[{...row.contributes.panels[0],ready:false}]}}).some(x=>x.surface==='panels')).toBe(false);
  });
  test('a layout key is not an invoke surface; stream directions are not interchangeable', () => {
    const req={v:1,pkg:row.pkg,id:'pick',surface:'composer.actions'};
    expect(validateWire('invoke',req)).toEqual([]);
    expect(validateWire('invoke',{...req,surface:'sidebar'}).length).toBeGreaterThan(0);
    expect(validateWire('streamUp',{t:'hello',v:[1]})).toEqual([]);
    expect(validateWire('streamDown',{t:'hello',v:[1]}).length).toBeGreaterThan(0);
    expect(validateWire('invokeResponse',{v:1,effects:[{type:'toast',text:'Ready'}]})).toEqual([]);
  });
  test('only catalog views within the actual panel budget are renderable', () => {
    expect(validateView({type:'text',text:'Ready'}).ok).toBe(true);
    expect(validateView({type:'script',text:'not a component'}).ok).toBe(false);
    expect(validateView({type:'text',text:'a'.repeat(40000)}).ok).toBe(false);
    expect(validateWire('manifest',{v:2,contributes:{}}).length).toBeGreaterThan(0);
  });
});
