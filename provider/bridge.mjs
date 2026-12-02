import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const targets = {
  win32: { name:'dsh-computer-use-windows',version:'0.2.1',arch:'x64',route:'community-native',requirements:['Interactive unlocked Windows session', 'Community tools do not implement the GXDE window lease; do not expose them to a remote controller.'] },
  darwin:{ name:'dsh-codex-computer-use',version:'0.1.0-experimental.5',arch:'arm64',route:'signed-node-mcp',requirements:['Separately installed signed runtime; no redistribution', 'Accessibility and Screen Recording grants', 'MCP discovery does not prove access to any app.'] },
}
// Read installation metadata only. Never import foreign code, bootstrap, change TCC or write Cordis configuration.
export function detectBridge({platform=process.platform,arch=process.arch,from=import.meta.url}={}) {
  const t = targets[platform]
  if (!t || arch !== t.arch) return {state:'unsupported',platform,arch}
  let metadata
  try { metadata = JSON.parse(readFileSync(createRequire(from).resolve(t.name+'/package.json'),'utf8')) }
  catch { return {...t,state:'notInstalled',platform,arch} }
  return {...t,state:metadata.name === t.name && metadata.version === t.version ? 'installedUnverified':'versionMismatch',installedVersion:metadata.version,platform,arch}
}
export function bridgeConfiguration(detection, allowedApps) {
  if (detection.state !== 'installedUnverified' || !Array.isArray(allowedApps) || !allowedApps.length || !allowedApps.every(x=>typeof x==='string' && x.trim()))
    throw Error('Install a verified-version provider and explicitly name permitted local apps first')
  const t = targets[detection.platform]
  if (!t || t.name !== detection.name || detection.arch !== t.arch || detection.installedVersion !== t.version) throw Error('Incompatible platform bridge')
  return [{insert:[{id:'gxde-local-computer-use',name:t.name,config:detection.platform === 'darwin'
    ? {allowedApps,permissionMode:'prompt',mode:'signed-node',autoSetup:false} : {allowedApps,requireApprovalForTyping:true}}]}]
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const detection = detectBridge()
  console.log(JSON.stringify(process.argv.length > 2 ? bridgeConfiguration(detection, process.argv.slice(2)) : detection,null,2))
}
