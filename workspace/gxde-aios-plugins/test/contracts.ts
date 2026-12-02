import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
export const contractsDir = process.env.GXDE_CONTRACTS_DIR ?? fileURLToPath(new URL('../../contracts/', import.meta.url));
export function shared<T>(file: string): T { return JSON.parse(readFileSync(resolve(contractsDir,file),'utf8')) as T; }
export const contract = shared<{version:number; parts:{uiSchema:string;uiFixture:string;qtProjection:string;protocol:string}}>('contract.json');
if (contract.version !== 1) throw new Error('Unsupported shared GXDE contract version: ' + contract.version);
