import { copyFileSync, mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
const root=process.env.GXDE_CONTRACTS_DIR ?? fileURLToPath(new URL('../../contracts/',import.meta.url));
const contract=JSON.parse(readFileSync(resolve(root,'contract.json'),'utf8'));
if(contract.version!==1)throw new Error('Unsupported shared GXDE contract version');
const desktop=new URL('../packages/desktop-control/dist/',import.meta.url);mkdirSync(desktop,{recursive:true});
copyFileSync(resolve(root,contract.parts.desktopSafetyTypes),new URL('w5-safety.d.ts',desktop));
