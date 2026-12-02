// Separate writer process. It exits before the actual native DSH host opens the store.
import { Context } from '@deepseek-ai/cordis';
import * as plugin from 'gxde-plugin-portal';
import { copyFile,readFile } from 'node:fs/promises';
import { join } from 'node:path';
const [sourcePath,inputDir]=process.argv.slice(2);
await copyFile(join(inputDir,'source.png'),sourcePath);
const ctx=new Context(),fiber=await ctx.plugin(plugin,{});
try {
  const portal=ctx.get('gxdePortal'); const scope={hostId:portal.hostId,workspaceId:null,sessionId:null};
  const first=await portal.stageFile(scope,{path:sourcePath,kind:'image',mediaType:'image/png',name:'source.png'},0);
  const second=await portal.stage(scope,{kind:'text',text:await readFile(join(inputDir,'text.txt'),'utf8'),name:'selection.txt'},first.snapshot.revision);
  process.stdout.write(JSON.stringify({scope,imageId:first.item.id,textId:second.item.id,revision:second.snapshot.revision,sourcePath}));
} finally { await fiber.dispose(); }
