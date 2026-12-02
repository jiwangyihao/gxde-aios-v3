import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
const root=process.env.GXDE_CONTRACTS_DIR ?? fileURLToPath(new URL('../../contracts/',import.meta.url));
const contract=JSON.parse(readFileSync(resolve(root,'contract.json'),'utf8'));
if(contract.version!==1)throw new Error('Unsupported shared GXDE contract version');
const bytes=readFileSync(resolve(root,contract.parts.qtProjection));
const rules=JSON.parse(bytes.toString('utf8'));
if(rules.kind!=='gxde-local-ui-projection' || new Set(rules.slots).size!==6 ||
  [...Object.values(rules.ordinary),...Object.values(rules.placements)].some(slot=>!rules.slots.includes(slot))) {
  throw new Error('Invalid W1 Qt layout projection');
}
const dist=new URL('../packages/plugin-kit/dist/',import.meta.url);mkdirSync(dist,{recursive:true});
writeFileSync(new URL('slots.json',dist),bytes);
const desktop=new URL('../packages/desktop-control/dist/',import.meta.url);mkdirSync(desktop,{recursive:true});
copyFileSync(resolve(root,contract.parts.desktopSafetyTypes),new URL('w5-safety.d.ts',desktop));
