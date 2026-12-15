import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const registry = '@deepseek-ai/dsh-computer-use'
const version = '0.2.2-rc.1'
const targets = [
  { platform: 'win32', arches: ['x64', 'arm64'], version, official: true,
    name: '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native', route: 'cua-driver-native',
    requirements: ['@trycua/cua-driver@0.28.0 and matching Windows native SDK', 'Interactive unlocked Windows session'] },
  { platform: 'darwin', arches: ['arm64', 'x64'], version, official: true,
    name: '@deepseek-ai/dsh-experimental-cua-macos', route: 'dsh-cua',
    requirements: ['@deepseek-ai/dsh-cua-bundle@0.2.2-rc.1 for the full permission UI', 'Accessibility, Screen Recording and DSH application grants'] },
  { platform: 'win32', arches: ['x64'], version: '0.2.1', name: 'dsh-computer-use-windows', route: 'community-native',
    requirements: ['Interactive unlocked Windows session', 'DSH approval service and an explicit application list'] },
  { platform: 'darwin', arches: ['arm64'], version: '0.1.0-experimental.5', name: 'dsh-codex-computer-use', route: 'signed-node-mcp',
    requirements: ['Separately installed signed runtime; no redistribution', 'Accessibility and Screen Recording grants'] },
]
const candidates = (platform, arch) => targets.filter(t => t.platform === platform && t.arches.includes(arch))
// Read installation metadata only. Never import foreign code, bootstrap, change TCC or write Cordis configuration.
export function detectBridge({platform=process.platform,arch=process.arch,from=import.meta.url}={}) {
  const options = candidates(platform, arch)
  if (!options.length) return { state: 'unsupported', platform, arch }
  const host = createRequire(from)
  for (const t of options) {
    const info = { ...t, arch, gxdeWindowLease: false }
    let path
    try { path = host.resolve(t.name + '/package.json') }
    catch (error) {
      if (error.code === 'MODULE_NOT_FOUND') continue
      return { ...info, state: 'invalidInstallation' }
    }
    // Never downgrade a broken or incompatible official installation to another driver.
    try {
      const pkg = JSON.parse(readFileSync(path, 'utf8'))
      info.installedVersion = pkg.version
      if (pkg.name !== t.name || pkg.version !== t.version) return { ...info, state: 'versionMismatch' }
      if (t.official) {
        const peer = host.resolve(registry + '/package.json')
        if (pkg.peerDependencies?.[registry] !== version || createRequire(path).resolve(registry + '/package.json') !== peer ||
            JSON.parse(readFileSync(peer, 'utf8')).version !== version) return { ...info, state: 'incompatibleRegistry' }
      }
      return { ...info, state: 'installedUnverified' }
    } catch { return { ...info, state: 'invalidInstallation' } }
  }
  return { ...options[0], state: 'notInstalled', arch }
}
export function bridgeConfiguration(detection, allowedApps) {
  const { platform, arch, name } = detection
  const t = candidates(platform, arch).find(t => t.name === name)
  if (!t || detection.state !== 'installedUnverified' || detection.installedVersion !== t.version)
    throw Error('Incompatible or missing platform bridge')
  // Neither official adapter enforces an app-name allowlist. Never silently discard a requested restriction.
  if (t.official) {
    if (allowedApps !== undefined) throw Error('This official provider cannot enforce an allowedApps name list')
    return [{ insert: [
      { id: 'cua-provider-registry', name: registry },
      { id: 'cua', name, disabled: true, config: platform === 'darwin' ? { agentPreset: 'ptc' } : {} },
    ] }]
  }
  if (!Array.isArray(allowedApps) || !allowedApps.length || !allowedApps.every(app =>
    typeof app === 'string' && app.trim() === app && app.replace(/\.exe$/i, '').trim() && !app.includes('*')))
    throw Error('Explicitly name permitted local apps first')
  return [{ insert: [{ id: 'gxde-local-computer-use', name, disabled: true, config: platform === 'darwin'
    ? { allowedApps, permissionMode: 'prompt', mode: 'signed-node', autoSetup: false }
    : { allowedApps, requireApprovalForTyping: true } }] }]
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const detection = detectBridge()
  const args = process.argv.slice(2)
  const result = !args.length ? detection : bridgeConfiguration(detection, args.length === 1 && args[0] === '--patch' ? undefined : args)
  console.log(JSON.stringify(result, null, 2))
}
